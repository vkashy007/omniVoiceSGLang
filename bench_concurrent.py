"""
Concurrent TTS benchmark — measures TTFA and RTF under load.

Usage:
  python bench_concurrent.py [--users N] [--voice Anna] [--url http://localhost:8095]
"""

import argparse
import asyncio
import time

import aiohttp

TEXTS = [
    "Namaste! Aaj hum trigonometry ke baare mein baat karenge.",
    "Great question! Let's work through this algebra problem step by step.",
    "The mitochondria is the powerhouse of the cell — let's explore why.",
    "Think about it this way: every fraction is just a division waiting to happen.",
    "Excellent work! Now let's try a harder version of this problem.",
    "Remember, practice is the key to mastering any language skill.",
    "Today we will learn about photosynthesis and how plants make food.",
    "Let me explain the Pythagorean theorem with a simple right triangle.",
]


async def single_request(session: aiohttp.ClientSession, url: str, text: str, voice: str, idx: int):
    payload = {"input": text, "voice": voice, "response_format": "pcm"}
    t_start = time.perf_counter()
    ttfa = None
    total_bytes = 0

    async with session.post(f"{url}/v1/audio/speech", json=payload, timeout=aiohttp.ClientTimeout(total=120)) as resp:
        if resp.status != 200:
            body = await resp.text()
            print(f"[user{idx}] ERROR {resp.status}: {body}")
            return None

        async for chunk in resp.content.iter_chunked(4096):
            if ttfa is None:
                ttfa = time.perf_counter() - t_start
            total_bytes += len(chunk)

    elapsed = time.perf_counter() - t_start
    # raw PCM, 16-bit, 24kHz mono
    duration = total_bytes / (24000 * 2)
    rtf = elapsed / duration if duration > 0 else 0

    print(
        f"[user{idx:2d}] TTFA={ttfa*1000:.0f}ms  dur={duration:.2f}s  elapsed={elapsed:.2f}s  RTF={rtf:.3f}"
    )
    return {"ttfa": ttfa, "duration": duration, "elapsed": elapsed, "rtf": rtf}


async def run_bench(url: str, n_users: int, voice: str):
    print(f"\nBenchmark: {n_users} concurrent users → {url}  voice={voice}")
    texts = [TEXTS[i % len(TEXTS)] for i in range(n_users)]

    connector = aiohttp.TCPConnector(limit=n_users + 2)
    async with aiohttp.ClientSession(connector=connector) as session:
        tasks = [single_request(session, url, texts[i], voice, i + 1) for i in range(n_users)]
        t0 = time.perf_counter()
        results = await asyncio.gather(*tasks)
        wall = time.perf_counter() - t0

    results = [r for r in results if r]
    if not results:
        print("All requests failed.")
        return

    avg_ttfa = sum(r["ttfa"] for r in results) / len(results)
    avg_rtf  = sum(r["rtf"]  for r in results) / len(results)
    print(f"\n--- Summary ({len(results)}/{n_users} ok) ---")
    print(f"  Avg TTFA : {avg_ttfa*1000:.0f} ms")
    print(f"  Avg RTF  : {avg_rtf:.3f}")
    print(f"  Wall time: {wall:.2f}s")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=5)
    parser.add_argument("--voice", type=str, default="Anna")
    parser.add_argument("--url", type=str, default="http://localhost:8095")
    args = parser.parse_args()
    asyncio.run(run_bench(args.url, args.users, args.voice))


if __name__ == "__main__":
    main()
