"""Genera un lote de 15 videos (5 por canal) usando flow_daily_factory (~150 créditos)."""

from __future__ import annotations

import argparse
from datetime import timedelta

import flow_daily_factory as fdf


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera 5 videos por canal (15 total) en Flow.")
    parser.add_argument("--days", type=int, default=5, help="Días a generar por canal (default: 5)")
    parser.add_argument("--start-offset", type=int, default=1, help="Offset desde hoy en días (default: 1 = mañana)")
    parser.add_argument("--model", default="veo-lite", help="Modelo Flow (default: veo-lite)")
    parser.add_argument("--scene1-duration", type=float, default=5.0, help="Duración escena 1 (default: 5.0)")
    args = parser.parse_args()

    state = fdf.load_state()
    base_date = fdf.now_local().date()
    total_ok = 0

    for offset in range(args.start_offset, args.start_offset + args.days):
        day_str = (base_date + timedelta(days=offset)).isoformat()
        for channel in fdf.CHANNELS:
            if fdf.is_channel_done_for_day(state, day_str, channel):
                print(f"[SKIP] {channel} {day_str} ya existe.")
                continue
            print(f"[RUN] Generando {channel} para {day_str}...")
            ok = fdf.produce_one_for_day(
                state=state,
                day_str=day_str,
                channel=channel,
                model=args.model,
                scene1_duration=args.scene1_duration,
            )
            if ok:
                total_ok += 1
                fdf.save_state(state)

    print(f"\nListo. Videos nuevos generados en este lote: {total_ok}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
