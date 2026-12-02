#!/usr/bin/env python3
"""Probe the routing-group endpoint: does content appear after reasoning?"""
import json, os, time, urllib.request
endpoint = os.environ["FLEXCELL_LLM_ENDPOINT"]
model = os.environ["FLEXCELL_LLM_MODEL"]
key = open(os.path.expanduser(os.environ["FLEXCELL_LLM_API_KEY_FILE"])).read().strip()
prompt = ("You author a tiny robot program. Reply with ONE raw Python program, no prose. "
          "The program prints the numbers 1 to 3.")
for max_tokens in (2048, 8192):
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": max_tokens, "temperature": 0.1}
    request = urllib.request.Request(endpoint, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer %s" % key})
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            doc = json.loads(response.read().decode())
    except Exception as exc:
        print("max_tokens=%d -> EXC %s: %s" % (max_tokens, type(exc).__name__, exc))
        continue
    choice = (doc.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content")
    reasoning = message.get("reasoning_content") or ""
    usage = doc.get("usage") or {}
    print("max_tokens=%d wall=%.1fs finish=%s" % (max_tokens, time.time() - started,
                                                  choice.get("finish_reason")))
    print("  content_len=%s reasoning_len=%d usage=%s"
          % (len(content) if isinstance(content, str) else content, len(reasoning),
             {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}))
    if isinstance(content, str):
        print("  content[:200]=%r" % content[:200])
