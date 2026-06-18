#!/usr/bin/env python3
"""
Concurrent TTS benchmark for MOSS-TTS / SGLang-Omni.
Measures TTFA (time-to-first-audio) and RTF under load.

Usage:
  python scripts/bench_concurrent.py [--users N] [--voice Anna] [--url http://localhost:8095]
"""

import argparse
import asyncio
import time

import aiohttp

TEXTS = [
    "Namaste! Aaj hum trigonometry ke baare mein baat karenge aur kuchh naye sawaal hain.",
    "Great question! Let's work through this algebra problem step by step together.",
    "The mitochondria is the powerhouse of the cell — let's explore why that is the case.",
    "Think about it this way: every fraction is just a division waiting to happen today.",
    "Excellent work! Now let's try a harder version of this problem with new numbers.",
    "Remember, practice is the key to mastering any language skill, so keep going.",
    "Today we will learn about photosynthesis and how plants make food from sunlight.",
    "Let me explain the Pythagorean theorem using a simple right triangle example now.",
]


async def single_request(
    session: aiohttp.ClientSession, url: str, text: str, voice: str, idx: int
):
    payload = {"input": text, "voice": voice, "response_format": "pcm"}
    t_start = time.perf_counter()
    ttfa = None
    total_bytes = 0

    try:
        async with session.post(
            f"{url}/v1/audio/speech",
            json=payload,
            timeout=aiohttp.ClientTimeout(total=180),
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"[user{idx:2d}] ERROR {resp.status}: {body[:120]}")
                return None

            async for chunk in resp.content.iter_chunked(4096):
                if ttfa is None:
                    ttfa = time.perf_counter() - t_start
                total_bytes += len(chunk)

    except Exception as e:
        print(f"[user{idx:2d}] EXCEPTION: {e}")
        return None

    elapsed = time.perf_counter() - t_start
    # raw PCM 16-bit 24kHz mono
    duration = total_bytes / (24000 * 2)
    rtf = elapsed / duration if duration > 0 else 0

    print(
        f"[user{idx:2d}] TTFA={ttfa*1000:.0f}ms  "
        f"dur={duration:.2f}s  elapsed={elapsed:.2f}s  RTF={rtf:.3f}"
    )
    return {"ttfa": ttfa, "duration": duration, "elapsed": elapsed, "rtf": rtf}


async def run_bench(url: str, n_users: int, voice: str):
    print(f"\n{'='*60}")
    print(f"MOSS-TTS benchmark: {n_users} concurrent users")
    print(f"  Server : {url}")
    print(f"  Voice  : {voice}")
    print(f"{'='*60}")

    texts = [TEXTS[i % len(TEXTS)] for i in range(n_users)]
    connector = aiohttp.TCPConnector(limit=n_users + 4)

    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [
            single_request(session, url, texts[i], voice, i + 1)
            for i in range(n_users)
        ]
        t0 = time.perf_counter()
        results = await asyncio.gather(*tasks)
        wall = time.perf_counter() - t0

    results = [r for r in results if r]
    if not results:
        print("All requests failed.")
        return

    n_ok = len(results)
    avg_ttfa  = sum(r["ttfa"]  for r in results) / n_ok
    avg_rtf   = sum(r["rtf"]   for r in results) / n_ok
    p95_ttfa  = sorted(r["ttfa"] for r in results)[int(n_ok * 0.95)]

    print(f"\n{'─'*40}")
    print(f"  Requests : {n_ok}/{n_users} ok")
    print(f"  Avg TTFA : {avg_ttfa*1000:.0f} ms")
    print(f"  P95 TTFA : {p95_ttfa*1000:.0f} ms")
    print(f"  Avg RTF  : {avg_rtf:.3f}  (< 1.0 = faster than realtime)")
    print(f"  Wall     : {wall:.2f}s")
    print(f"{'─'*40}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--users", type=int, default=5)
    p.add_argument("--voice", type=str, default="Narrator")
    p.add_argument("--url", type=str, default="http://localhost:8095")
    args = p.parse_args()
    asyncio.run(run_bench(args.url, args.users, args.voice))


if __name__ == "__main__":
    main()
