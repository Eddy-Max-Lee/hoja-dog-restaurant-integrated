"""Export the exact voice lines from the public one-click booking preview."""
import argparse
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

TAIPEI = ZoneInfo("Asia/Taipei")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://twtools.xyz/u/booking-preview")
    parser.add_argument("--date", type=datetime.fromisoformat, help="Date on which the demo is run, in Taipei")
    parser.add_argument("--chrome", type=Path, help="Use an existing Chrome executable")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.chrome) if args.chrome else None)
        page = browser.new_page(timezone_id=TAIPEI.key)
        if args.date:
            when = args.date.replace(tzinfo=TAIPEI) if args.date.tzinfo is None else args.date.astimezone(TAIPEI)
            page.clock.set_fixed_time(when)
        page.goto(args.url)
        page.evaluate("""() => {
            speakerOn = false;
            document.querySelector('#spkBtn').setAttribute('aria-pressed', 'false');
        }""")
        page.locator("#quickStart").click()
        log = page.locator("#replayLog")
        log.wait_for(state="visible", timeout=45000)
        log.locator("summary").click()
        rows = page.locator("#replayTranscript .msg.agent, #replayTranscript .msg.clerk").evaluate_all(
            """items => items.map(item => {
                const bubble = item.querySelector('.b').cloneNode(true);
                bubble.querySelector('.who').remove();
                return {
                    role: item.classList.contains('agent') ? 'agent' : 'clerk',
                    text: bubble.textContent.trim()
                };
            })"""
        )
        browser.close()

    seen = set()
    unique_lines = []
    for row in rows:
        key = (row["role"], row["text"])
        if key not in seen:
            seen.add(key)
            unique_lines.append(row)
    if {row["role"] for row in unique_lines} != {"agent", "clerk"}:
        raise RuntimeError("The demo did not produce dialogue from both roles")
    args.output.write_text(json.dumps(unique_lines, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(unique_lines)} lines from both roles.")


if __name__ == "__main__":
    main()
