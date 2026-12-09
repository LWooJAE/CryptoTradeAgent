"""Render an LLM journal note from a fixed, synthetic paper-trading example."""

import argparse
import json
from decimal import Decimal

# Synthetic closed-trade P&L in USDT, with fees already included.
DEMO_NET_PNL = ("2.50", "-1.10", "0.00", "1.80")


def summarize(amounts):
    values = [Decimal(amount) for amount in amounts]
    wins = sum(value > 0 for value in values)
    return {
        "source": "synthetic",
        "closed_trades": len(values),
        "wins": wins,
        "losses": sum(value < 0 for value in values),
        "breakeven": values.count(Decimal("0")),
        "win_rate_pct": round(100 * wins / len(values), 2) if values else None,
        "net_pnl_usdt": format(sum(values, Decimal("0")), ".2f"),
    }


def journal_note(client, model, summary):
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": (
                "당신은 페이퍼 트레이딩 일지 편집자입니다. 제공된 모의 집계만 사용해 "
                "한국어 두 문장으로 요약하세요. 첫 문장에 거래 수와 순손익을, "
                "둘째 문장에 승률과 표본 크기를 적으세요."
            )},
            {"role": "user", "content": json.dumps(summary, ensure_ascii=False)},
        ],
    )
    note = response.choices[0].message.content
    if not note or not note.strip():
        raise ValueError("The model returned an empty journal note.")
    return note.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Request a journal note using this OpenAI model ID.")
    args = parser.parse_args()
    summary = summarize(DEMO_NET_PNL)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.model:
        from openai import OpenAI

        with OpenAI() as client:
            print(journal_note(client, args.model, summary))


if __name__ == "__main__":
    main()
