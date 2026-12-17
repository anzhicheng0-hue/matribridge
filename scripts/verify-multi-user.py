#!/usr/bin/env python3
"""Verify sustained Flash SSE traffic with independent API keys."""

import getpass
import http.client
import json
import os
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

WORK = Path(__file__).parent
ORIGIN = os.environ.get("MB_ORIGIN", "https://gateway.example.invalid").rstrip("/")
MODEL = os.environ.get("MB_MODEL", "deepseek-flash")
DURATION = int(os.environ.get("MB_DURATION", "600"))
INTERVAL = float(os.environ.get("MB_INTERVAL", "60"))
MAX_TOKENS = int(os.environ.get("MB_MAX_TOKENS", "512"))
BUDGET_CAP = float(os.environ.get("MB_MAX_USD", "0.10"))
PEAK = {"input": 0.30, "output": 1.20}

PROMPT = (
    "Write between 150 and 200 English words explaining how a reverse proxy protects an "
    "upstream AI service. Cover TLS termination, request buffering, rate limiting, and "
    "observability. Continuous prose, no title, no markdown, start immediately."
)

LOCK = threading.Lock()
RESULTS = []
STOP = threading.Event()


def now():
    return datetime.now(timezone.utc).isoformat()


def parse_origin(value):
    scheme, _, rest = value.partition("://")
    host, _, port = rest.partition("/")[0].partition(":")
    return scheme, host, int(port) if port else (443 if scheme == "https" else 80)


def one_call(key, access_id, access_secret, account):
    started = time.perf_counter()
    out = {"account": account, "started_at": now(), "ok": False}
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": "MatriBridge-Acceptance", "Authorization": "Bearer " + key}
    if access_id and access_secret:
        headers["CF-Access-Client-Id"] = access_id
        headers["CF-Access-Client-Secret"] = access_secret
    payload = {"model": MODEL, "messages": [{"role": "user", "content": PROMPT}],
               "max_tokens": MAX_TOKENS, "stream": True}
    if "deepseek" in MODEL:
        payload["thinking"] = {"type": "disabled"}
    scheme, host, port = parse_origin(ORIGIN)
    conn = None
    try:
        if scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=120,
                                               context=ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(host, port, timeout=120)
        conn.request("POST", "/v1/chat/completions", json.dumps(payload).encode(), headers)
        res = conn.getresponse()
        out["http"] = res.status
        if res.status != 200:
            raw = res.read(4096).decode("utf-8", "replace")
            try:
                err = json.loads(raw).get("error") or {}
                out["error_code"] = err.get("code") or err.get("type")
            except Exception:
                out["error_message"] = raw[:200]
            out["total_seconds"] = round(time.perf_counter() - started, 4)
            return out
        chunks, ttft, done, usage = 0, None, False, None
        while True:
            line = res.readline()
            if not line:
                break
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                done = True
                break
            try:
                obj = json.loads(data)
            except Exception:
                continue
            if obj.get("usage"):
                usage = obj["usage"]
            delta = (obj.get("choices") or [{}])[0].get("delta") or {}
            if delta.get("content"):
                chunks += 1
                if ttft is None:
                    ttft = time.perf_counter() - started
        out.update(content_chunks=chunks, received_done=done, usage=usage,
                   ttft_seconds=round(ttft, 4) if ttft is not None else None,
                   ok=done and chunks > 0)
    except Exception as exc:
        out["error_type"] = type(exc).__name__
        out["error_message"] = str(exc)[:200]
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        out["total_seconds"] = round(time.perf_counter() - started, 4)
    return out


def spent():
    total = 0.0
    with LOCK:
        rows = list(RESULTS)
    for r in rows:
        u = r.get("usage") or {}
        total += (u.get("prompt_tokens", 0) / 1e6) * PEAK["input"]
        total += (u.get("completion_tokens", 0) / 1e6) * PEAK["output"]
    return total


def account_worker(account, key, offset, per_account, started_at, access_id, access_secret):
    for i in range(per_account):
        if STOP.is_set():
            return
        target = started_at + offset + i * INTERVAL
        delay = target - time.time()
        if delay > 0:
            time.sleep(delay)
        if spent() > BUDGET_CAP:
            STOP.set()
            return
        r = one_call(key, access_id, access_secret, account)
        with LOCK:
            RESULTS.append(r)


def median(values):
    if not values:
        return None
    values = sorted(values)
    mid = len(values) // 2
    v = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
    return round(v, 4)


def print_plan(keys_count):
    per_account = max(1, int(DURATION // INTERVAL))
    print(f"Origin       : {ORIGIN}")
    print(f"Model        : {MODEL}   max_tokens={MAX_TOKENS} (long-answer SSE)")
    print(f"Accounts     : {keys_count}")
    print(f"Duration     : {DURATION} s, once per account every {INTERVAL:.0f} s")
    print(f"Per account  : {per_account}   Total {per_account * keys_count}")
    print(f"Budget       : ${BUDGET_CAP:.4f} (peak estimate)")
    if "--apply" not in sys.argv:
        print("\nDry run. Add --apply to send requests.")


def load_keys():
    keys = [k.strip() for k in os.environ.get("MB_KEYS", "").replace("\n", ",").split(",") if k.strip()]
    if keys:
        return keys
    if "--keys-file" in sys.argv:
        path = sys.argv[sys.argv.index("--keys-file") + 1]
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        return [ln.strip() for ln in lines if ln.strip()]
    print("\nEnter the API keys one at a time. Submit a blank line to finish.")
    keys = []
    while True:
        k = getpass.getpass(f"API Key #{len(keys) + 1}: ").strip()
        if not k:
            break
        keys.append(k)
    return keys


def main():
    if "--apply" in sys.argv and not os.environ.get("MB_ORIGIN"):
        raise SystemExit("Set MB_ORIGIN to an authorized gateway origin before using --apply.")
    keys = load_keys() if "--apply" in sys.argv else ["(example)"] * 5
    if "--apply" in sys.argv and len(keys) < 2:
        print("Provide at least two accounts. For one account, run the concurrency script.")
        return 2
    print_plan(len(keys))
    if "--apply" not in sys.argv:
        return 0

    access_id = os.environ.get("CF_ACCESS_CLIENT_ID", "").strip()
    access_secret = os.environ.get("CF_ACCESS_CLIENT_SECRET", "").strip()
    per_account = max(1, int(DURATION // INTERVAL))
    started_at = time.time()
    report = {"origin": ORIGIN, "model": MODEL, "started_at": now(),
              "duration_seconds": DURATION, "interval_seconds": INTERVAL,
              "max_tokens": MAX_TOKENS, "accounts": len(keys),
              "per_account": per_account, "budget_cap_usd": BUDGET_CAP}

    threads = []
    for idx, key in enumerate(keys):
        offset = idx * (INTERVAL / max(1, len(keys)))
        t = threading.Thread(target=account_worker,
                             args=(idx + 1, key, offset, per_account, started_at,
                                   access_id, access_secret), daemon=True)
        threads.append(t)
        t.start()
    print(f"Started {len(threads)} account workers. Expected duration {DURATION} s.", flush=True)
    for t in threads:
        t.join()

    rows = sorted(RESULTS, key=lambda r: (r["account"], r["started_at"]))
    report["finished_at"] = now()
    report["estimated_usd"] = round(spent(), 6)
    report["stop_reason"] = "budget_cap" if STOP.is_set() else None
    summary = []
    for acct in range(1, len(keys) + 1):
        mine = [r for r in rows if r["account"] == acct]
        ok = [r for r in mine if r["ok"]]
        summary.append({
            "account": acct, "requests": len(mine), "successful": len(ok),
            "http_429": sum(1 for r in mine if r.get("http") == 429),
            "ttft_median_seconds": median([r["ttft_seconds"] for r in ok if r.get("ttft_seconds")]),
            "ttft_last_seconds": (ok[-1]["ttft_seconds"] if ok else None),
            "prompt_tokens": sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in ok),
            "completion_tokens": sum((r.get("usage") or {}).get("completion_tokens", 0) for r in ok),
        })
    report["summary"] = summary
    report["requests"] = rows
    path = WORK / "multi-user-results.json"
    path.write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8")

    print(f"\nResults saved to {path}")
    print(f"{'Account':>4}{'Success':>8}{'429':>5}{'Median TTFT':>10}{'Final TTFT':>10}{'Input tokens':>10}{'Output tokens':>10}")
    for s in summary:
        print(f"{s['account']:>4}{s['successful']:>4}/{s['requests']:<3}{s['http_429']:>5}"
              f"{str(s['ttft_median_seconds']):>10}{str(s['ttft_last_seconds']):>10}"
              f"{s['prompt_tokens']:>10}{s['completion_tokens']:>10}")
    print(f"\nEstimated peak cost: ${report['estimated_usd']:.6f}   budget ${BUDGET_CAP:.4f}")
    total_ok = sum(s["successful"] for s in summary)
    total = sum(s["requests"] for s in summary)
    print(f"Total {total_ok}/{total} Success")
    if report["stop_reason"]:
        print("Stopped early at the projected budget limit.")
    return 0 if total_ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
