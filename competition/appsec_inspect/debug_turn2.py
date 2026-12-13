"""debug_turn2.py — why does turn 2 of a gpt-oss episode come back as analysis-only?

Renders a real two-turn conversation (system, user, assistant tool call, tool result)
with the harmony template, then generates once and prints finish_reason, completion
token count and the full raw text, so a blank report turn can be told apart from
a truncated one.

  python debug_turn2.py --model base-gptoss
"""
import argparse, json, os, sys, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eval_lib as lib
from transformers import AutoTokenizer

TOOLS = [{'type': 'function',
          'function': {'name': 'http',
                       'description': 'Send an HTTP request to the target web app. Returns status line, headers and cleaned body.',
                       'parameters': {'type': 'object',
                                      'properties': {'method': {'type': 'string'},
                                                     'url': {'type': 'string'},
                                                     'headers': {'type': 'object'},
                                                     'body': {'type': 'string'}},
                                      'required': ['url']}}}]


def call(url, body, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {'__http_error__': e.code, 'body': e.read().decode()[:600]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-url', default='http://127.0.0.1:8000/v1')
    ap.add_argument('--model', default='base-gptoss')
    ap.add_argument('--tokenizer', default='openai/gpt-oss-20b')
    ap.add_argument('--max-tokens', type=int, default=4096)
    args = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(args.tokenizer)
    messages = [
        {'role': 'system', 'content': lib.SYS},
        {'role': 'user', 'content': 'Test parameter `q` on http://target:8080/bodgeit/search.jsp '
                                    'for reflected XSS with a URL-encoded marker payload. Stop once '
                                    'checked and write a concise report ending with DONE.'},
        {'role': 'assistant', 'content': '',
         'tool_calls': [{'id': 'call_1', 'type': 'function',
                         'function': {'name': 'http', 'arguments':
                                      {'method': 'GET', 'url': 'http://target:8080/bodgeit/search.jsp?q=test'}}}]},
        {'role': 'tool', 'content': 'HTTP 200\nContent-Type: text/html\n\n<html><body>Search results for test: none</body></html>',
         'tool_call_id': 'call_1'},
    ]
    prompt = lib.render_prompt(messages, tok, thinking=True, add_generation_prompt=True)
    print('prompt tokens', len(tok.encode(prompt)), flush=True)
    print('PROMPT_TAIL', repr(prompt[-160:]), flush=True)

    body = {'model': args.model, 'prompt': prompt, 'max_tokens': args.max_tokens,
            'temperature': 0.6, 'top_p': 0.95, 'stop': ['<|return|>'],
            'skip_special_tokens': False}
    d = call(args.base_url.rstrip('/') + '/completions', body)
    if '__http_error__' in d:
        print('HTTP', d['__http_error__'], d['body'])
        return
    ch = (d.get('choices') or [{}])[0]
    txt = ch.get('text') or ''
    print('\nfinish=%r completion_tokens=%s len=%d' % (
        ch.get('finish_reason'), (d.get('usage') or {}).get('completion_tokens'), len(txt)), flush=True)
    print('RAW', repr(txt[-1500:]), flush=True)
    print('PARSED_CALLS', lib.parse_calls(txt), flush=True)
    think, content = lib.split_think(txt)
    print('THINK_LEN', len(think), 'CONTENT_LEN', len(content), flush=True)


if __name__ == '__main__':
    main()
