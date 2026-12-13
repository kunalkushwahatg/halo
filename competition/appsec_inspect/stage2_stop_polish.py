"""stage2_stop_polish.py — HF-assisted stage 2: teach the STOP decision, nothing else.

Stage 1 (Halo SFT, 3 epochs on 364 rows) taught the local behaviour (tool-call formatting,
tight probing) but not termination: at eval the model's thinking says "now let me write the
final report" and it emits another tool call 82% of the time. Stage 2 fixes exactly that one
decision:

  * data    : sft_v4_budget.jsonl — the same 364 INTACT rows (no truncation), with the exact
              eval-time BUDGET_NOTICE user turn inserted before the final report on ~43% of
              rows, stratified by episode length (30/35/40/60/70%).
  * masking : ONLY the last assistant turn (reasoning + report + DONE) is trained. Every
              earlier tool-call turn is -100, so the gradient lands on "when the evidence is
              in, stop and report" and does not re-teach the tool-call style that stage 1
              already got right.
  * init    : base Qwen3.5-4B + the stage-1 LoRA weights (checkpoint-38), trainable.
  * recipe  : 1 epoch, lr 2e-5 cosine, per-device batch 1 x grad-accum 8, bf16, max_length 16384.

Why not LLM-truncate trajectories at an arbitrary k: cutting before the first proof turn would
supervise a report the prefix does not support, i.e. teach hallucinated evidence.

Run inside the Halo image (has torch/transformers/peft):
  python3 /work/sft/stage2_stop_polish.py --adapter-sub checkpoint-38 --push-to <repo>
"""
import argparse, json, os, sys

import torch
from datasets import Dataset
from huggingface_hub import HfApi, snapshot_download
from peft import PeftModel
from transformers import (AutoModelForCausalLM, AutoTokenizer, Trainer,
                          TrainingArguments)

IM_START, IM_END = '<|im_start|>', '<|im_end|>'


def build_rows(path, tok, tools, max_length):
    """Tokenise every row and mask everything but the final assistant turn."""
    rows = [json.loads(l) for l in open(path, encoding='utf-8') if l.strip()]
    enc = []
    for r in rows:
        msgs = r['messages']
        assert msgs[-1]['role'] == 'assistant' and not msgs[-1].get('tool_calls'), \
            'row must end with the plain-text report turn'
        prefix = tok.apply_chat_template(msgs[:-1], tokenize=False,
                                        add_generation_prompt=True, tools=tools)
        full = tok.apply_chat_template(msgs, tokenize=False,
                                       add_generation_prompt=False, tools=tools)
        p_ids = tok(prefix, add_special_tokens=False).input_ids
        f_ids = tok(full, add_special_tokens=False).input_ids
        if f_ids[:len(p_ids)] != p_ids:
            raise SystemExit('prefix is not a token prefix of the full render; refusing to mask blindly')
        span = f_ids[len(p_ids):]
        if '<|im_end|>' not in tok.decode(span):
            raise SystemExit('masked span does not end the assistant turn')
        ids = f_ids[:max_length]
        labels = ([-100] * len(p_ids) + span)[:max_length]
        enc.append({'input_ids': ids, 'labels': labels,
                    'n_sup': sum(1 for x in labels if x != -100)})
    return enc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default='Qwen/Qwen3.5-4B')
    ap.add_argument('--adapter-repo', default='kunalkushwaha/qwen3.5-4b-appsec-lora-v4')
    ap.add_argument('--adapter-sub', default='checkpoint-38')
    ap.add_argument('--data', default='/work/sft/sft_v4_budget.jsonl')
    ap.add_argument('--out', default='/work/out-stop')
    ap.add_argument('--push-to', default='kunalkushwaha/qwen3.5-4b-appsec-lora-v4-stop')
    ap.add_argument('--lr', type=float, default=2e-5)
    ap.add_argument('--epochs', type=float, default=1.0)
    ap.add_argument('--max-length', type=int, default=16384)
    ap.add_argument('--grad-accum', type=int, default=8)
    ap.add_argument('--warmup-ratio', type=float, default=0.05)
    ap.add_argument('--max-rows', type=int, default=0)
    ap.add_argument('--grad-checkpointing', default='1')
    args = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(args.base, trust_remote_code=True)
    adapter_dir = snapshot_download(args.adapter_repo, allow_patterns=[args.adapter_sub + '/*'],
                                    local_dir='/ckpt')
    adapter_dir = os.path.join('/ckpt', args.adapter_sub)

    model = None
    for attn in ('flash_attention_2', 'sdpa'):
        try:
            model = AutoModelForCausalLM.from_pretrained(
                args.base, torch_dtype=torch.bfloat16, attn_implementation=attn,
                trust_remote_code=True, device_map={'': 0})
            print('loaded with attn_implementation=%s' % attn, flush=True)
            break
        except Exception as e:
            print('attn %s unavailable (%s), falling back' % (attn, str(e)[:80]), flush=True)
    if model is None:
        raise SystemExit('could not load the base model')
    model = PeftModel.from_pretrained(model, adapter_dir, is_trainable=True)
    model.print_trainable_parameters()
    # 4B on one GPU: activations, not weights, are what fill the card (the first attempt
    # OOMed at 95 GB without this).
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant': False})
    model.config.use_cache = False
    model.enable_input_require_grads()

    row0 = json.loads(open(args.data, encoding='utf-8').readline())
    tools = row0.get('tools')
    enc = build_rows(args.data, tok, tools, args.max_length)
    if args.max_rows:
        enc = enc[:args.max_rows]
    sup = [e['n_sup'] for e in enc]
    print('rows %d | supervised tokens per row: min %d median %d max %d'
          % (len(enc), min(sup), sorted(sup)[len(sup) // 2], max(sup)), flush=True)
    ds = Dataset.from_list(enc)

    def collate(batch):
        width = max(len(b['input_ids']) for b in batch)
        ids, lab, att = [], [], []
        for b in batch:
            pad = width - len(b['input_ids'])
            ids.append(b['input_ids'] + [tok.pad_token_id] * pad)
            lab.append(b['labels'] + [-100] * pad)
            att.append([1] * len(b['input_ids']) + [0] * pad)
        return {'input_ids': torch.tensor(ids), 'labels': torch.tensor(lab),
                'attention_mask': torch.tensor(att)}

    # 5% warmup, computed here: this image's TrainingArguments has no warmup_ratio
    steps_per_epoch = max(1, -(-len(ds) // args.grad_accum))
    total_steps = int(steps_per_epoch * args.epochs)
    warmup_steps = max(1, round(args.warmup_ratio * total_steps))
    print('steps/epoch %d | total %d | warmup %d' % (steps_per_epoch, total_steps, warmup_steps), flush=True)

    targs = TrainingArguments(
        output_dir=args.out, per_device_train_batch_size=1,
        gradient_accumulation_steps=args.grad_accum, num_train_epochs=args.epochs,
        learning_rate=args.lr, lr_scheduler_type='cosine',
        warmup_steps=warmup_steps,
        bf16=True, logging_steps=5, logging_first_step=True,
        # keep the epoch-2 and epoch-3 adapters: the comparison may need the earlier one
        save_strategy='epoch', save_total_limit=3,
        eval_strategy='no', report_to=[], dataloader_num_workers=2, seed=42)
    trainer = Trainer(model=model, args=targs, train_dataset=ds, data_collator=collate)
    trainer.train()

    os.makedirs(args.out, exist_ok=True)
    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    print('SAVED_ADAPTER', args.out, flush=True)

    api = HfApi(token=os.environ['HF_TOKEN'])
    api.create_repo(args.push_to, repo_type='model', exist_ok=True)
    api.upload_folder(folder_path=args.out, repo_id=args.push_to, repo_type='model')
    print('ADAPTER_PUSHED', args.push_to, flush=True)


if __name__ == '__main__':
    main()
