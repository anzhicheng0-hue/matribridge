#!/usr/bin/env python3
"""Verify Flash JSON and SSE at concurrency levels 1, 3, and 5."""

import concurrent.futures
import getpass
import http.client
import json
import os
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

WORK = Path(__file__).parent
ORIGIN = os.environ.get("MB_ORIGIN", "https://gateway.example.invalid").rstrip("/")
MODEL = os.environ.get("MB_MODEL", "deepseek-flash")
MAX_TOKENS = 512
STAGES = (1, 3, 5)
PER_MODE = int(os.environ.get("MB_PER_MODE", "5"))
BUDGET_CAP = float(os.environ.get("MB_MAX_USD", "0.05"))

THROTTLE = float(os.environ.get("MB_THROTTLE_SECONDS", "65"))

PEAK = {"input": 0.30, "output": 1.20}

PROMPT = (
    "Write between 150 and 200 English words explaining how an API gateway processes an AI "
    "request. Cover authentication, model routing, streaming delivery, and usage accounting. "
    "Use continuous prose, no title, no markdown, and start immediately."
)


def now():
    return datetime.now(timezone.utc).isoformat()


def parse_origin(value):
    scheme, _, rest = value.partition("://")
    host, _, port = rest.partition("/")[0].partition(":")
    return scheme, host, int(port) if port else (443 if scheme == "https" else 80)


def connect(headers):
    scheme, host, port = parse_origin(ORIGIN)
    if scheme == "https":
        return http.client.HTTPSConnection(host, port, timeout=120,
                                           context=ssl.create_default_context())
    return http.client.HTTPConnection(host, port, timeout=120)


def base_headers(creds):
    h = {"Content-Type": "application/json", "Accept": "application/json",
         "User-Agent": "MatriBridge-Acceptance"}
    if creds.get("access_id") and creds.get("access_secret"):
        h["CF-Access-Client-Id"] = creds["access_id"]
        h["CF-Access-Client-Secret"] = creds["access_secret"]
    if creds.get("api_key"):
        h["Authorization"] = "Bearer " + creds["api_key"]
    return h


def body_for(stream):
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": MAX_TOKENS,
        "stream": stream,
    }
    if "deepseek" in MODEL:
        payload["thinking"] = {"type": "disabled"}
    return json.dumps(payload).encode()


def one_call(headers, stream):
    """Send one request and return a structured result."""
    started = time.perf_counter()
    out = {"mode": "sse" if stream else "normal", "ok": False, "started_at": now()}
    conn = None
    try:
        conn = connect(headers)
        conn.request("POST", "/v1/chat/completions", body_for(stream), headers)
        res = conn.getresponse()
        out["http"] = res.status
        if res.status != 200:
            raw = res.read(4096).decode("utf-8", "replace")
            try:
                err = json.loads(raw).get("error") or {}
                out["error_code"] = err.get("code") or err.get("type")
                out["error_message"] = (err.get("message") or "")[:300]
            except Exception:
                out["error_message"] = raw[:300]
            out["total_seconds"] = round(time.perf_counter() - started, 4)
            return out

        if stream:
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
            out["content_chunks"] = chunks
            out["ttft_seconds"] = round(ttft, 4) if ttft is not None else None
            out["received_done"] = done
            out["usage"] = usage
            out["ok"] = done and chunks > 0
        else:
            payload = json.loads(res.read(4_000_000))
            msg = (payload.get("choices") or [{}])[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            out["usage"] = payload.get("usage")
            out["word_count"] = len(text.split())
            out["ok"] = bool(text)
    except Exception as exc:
        out["error_type"] = type(exc).__name__
        out["error_message"] = str(exc)[:300]
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        out["total_seconds"] = round(time.perf_counter() - started, 4)
    return out


def estimated_usd(results):
    total = 0.0
    for r in results:
        u = r.get("usage") or {}
        total += (u.get("prompt_tokens", 0) / 1e6) * PEAK["input"]
        total += (u.get("completion_tokens", 0) / 1e6) * PEAK["output"]
    return total


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    idx = max(0, min(len(values) - 1, int(round(len(values) * p)) - 1))
    return round(values[idx], 4)


def print_plan():
    total = len(STAGES) * PER_MODE * 2
    print(f"Origin       : {ORIGIN}")
    print(f"Model        : {MODEL}   max_tokens={MAX_TOKENS}")
    print(f"Stages       : {' / '.join(str(s) for s in STAGES)} Concurrency")
    print(f"Per stage    : JSON {PER_MODE} + SSE {PER_MODE}")
    print(f"Requests     : {total}")
    print(f"Budget       : ${BUDGET_CAP:.4f} (peak estimate)")
    print(f"Pacing       : Pause after 15 successes for {THROTTLE:.0f} s")
    if "--apply" not in sys.argv:
        print("\nDry run. Add --apply to send requests.")


def main():
    apply = "--apply" in sys.argv
    print_plan()
    if not apply:
        return 0

    creds = {
        "access_id": os.environ.get("CF_ACCESS_CLIENT_ID", "").strip(),
        "access_secret": os.environ.get("CF_ACCESS_CLIENT_SECRET", "").strip(),
        "api_key": os.environ.get("MB_API_KEY", "").strip(),
    }
    if not creds["api_key"]:
        print("\nEnter credentials. Leave both Access fields blank when Access is unnecessary.")
        if not creds["access_id"]:
            creds["access_id"] = getpass.getpass("Cloudflare Access Client ID: ").strip()
        if not creds["access_secret"]:
            creds["access_secret"] = getpass.getpass("Cloudflare Access Client Secret: ").strip()
        creds["api_key"] = getpass.getpass("MatriBridge API Key: ").strip()
    if not creds["api_key"]:
        print("Missing MatriBridge API key.")
        return 2

    headers = base_headers(creds)
    report = {"origin": ORIGIN, "model": MODEL, "started_at": now(),
              "max_tokens": MAX_TOKENS, "per_mode": PER_MODE,
              "budget_cap_usd": BUDGET_CAP, "peak_pricing": PEAK,
              "stages": [], "estimated_usd": 0.0}
    successes = 0
    all_results = []

    for concurrency in STAGES:
        stage = {"concurrency": concurrency, "groups": []}
        for stream in (False, True):
            mode = "sse" if stream else "normal"
            rows = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                futures = [pool.submit(one_call, headers, stream) for _ in range(PER_MODE)]
                for fut in concurrent.futures.as_completed(futures):
                    r = fut.result()
                    rows.append(r)
                    all_results.append(r)
                    if r["ok"]:
                        successes += 1
                        if successes % 15 == 0:
                            print(f"  Rate window reached. Pausing for {THROTTLE:.0f} s")
                            time.sleep(THROTTLE)
                    if r.get("http") == 429:
                        print(f"  HTTP 429. Pausing for {THROTTLE:.0f} s before continuing.")
                        time.sleep(THROTTLE)
                    if estimated_usd(all_results) > BUDGET_CAP:
                        print(f"  The projected cost reached ${BUDGET_CAP:.4f}. Stopping.")
                        report["stop_reason"] = "budget_cap"
                        break
            ok = [r for r in rows if r["ok"]]
            group = {
                "mode": mode, "requests": len(rows), "successful": len(ok),
                "http_429": sum(1 for r in rows if r.get("http") == 429),
                "p50_seconds": pct([r["total_seconds"] for r in ok], 0.5),
                "p95_seconds": pct([r["total_seconds"] for r in ok], 0.95),
                "ttft_p95_seconds": pct([r["ttft_seconds"] for r in ok
                                         if r.get("ttft_seconds") is not None], 0.95),
                "prompt_tokens": sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in ok),
                "completion_tokens": sum((r.get("usage") or {}).get("completion_tokens", 0) for r in ok),
            }
            stage["groups"].append(group)
            if report.get("stop_reason"):
                break
        report["stages"].append(stage)
        report["estimated_usd"] = round(estimated_usd(all_results), 6)
        if report.get("stop_reason"):
            break

    report["finished_at"] = now()
    report["estimated_usd"] = round(estimated_usd(all_results), 6)
    report["requests"] = all_results
    path = WORK / "flash-concurrency-results.json"
    path.write_text(json.dumps(report, ensure_ascii=True, indent=2), encoding="utf-8")

    print(f"\nResults saved to {path}")
    print(f"{'Concurrency':>4} {'Mode':<7}{'Success':>6}{'429':>5}{'P50':>8}{'P95':>8}{'TTFT P95':>9}")
    for st in report["stages"]:
        for g in st["groups"]:
            print(f"{st['concurrency']:>4} {g['mode']:<7}{g['successful']:>4}/{g['requests']:<2}"
                  f"{g['http_429']:>5}{str(g['p50_seconds']):>8}{str(g['p95_seconds']):>8}"
                  f"{str(g['ttft_p95_seconds']):>9}")
    print(f"\nEstimated peak cost: ${report['estimated_usd']:.6f}   budget ${BUDGET_CAP:.4f}")
    failed = [r for r in all_results if not r["ok"]]
    if failed:
        print(f"Failed {len(failed)} requests. First three:")
        for r in failed[:3]:
            print("  ", {k: r.get(k) for k in ("mode", "http", "error_code", "error_message") if r.get(k)})
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
