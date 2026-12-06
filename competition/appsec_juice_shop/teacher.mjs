export const teacher = 'deepseek-v4-1-flash-1017';

export async function getAnswer(apiKey, messages) {
  const response = await fetch('https://api.mistral.ai/v1/chat/completions', {
    method: 'POST',
    headers: { authorization: `Bearer ${apiKey}`, 'content-type': 'application/json' },
    body: JSON.stringify({ model: teacher, messages, temperature: 0, max_tokens: 1600 }),
    redirect: 'error',
    signal: AbortSignal.timeout(60_000),
  });
  if (!response.ok) throw new Error(`Mistral API returned HTTP ${response.status}.`);
  const payload = await response.json();
  const content = payload.choices?.[0]?.message?.content;
  const answer = Array.isArray(content)
    ? content.filter((part) => part.type === 'text').map((part) => part.text).join('')
    : content;
  return JSON.parse(answer.trim().replace(/^```(?:json)?\s*|\s*```$/g, ''));
}
