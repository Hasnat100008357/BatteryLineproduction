from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, PillowWriter
from matplotlib.patches import Circle, Rectangle


COMPONENTS = ("18650 cell", "Nickel strip", "BMS PCB", "Enclosure")
COLORS = ("#d28e36", "#398c91", "#7762a8", "#53945d")
STEPS = ("Make", "QC", "Bin", "Assembly", "Final QC", "Pack", "Shipped")


def main() -> None:
    fig, axis = plt.subplots(figsize=(13, 7), facecolor="#f4f6f5")
    axis.set_facecolor("#f4f6f5")
    axis.set_xlim(-0.2, 7.3)
    axis.set_ylim(-1.0, 4.7)
    axis.axis("off")
    station_positions = (1.0, 1.95, 2.9, 4.0, 5.0, 6.0, 6.9)
    for column, step_name in enumerate(STEPS):
        axis.text(station_positions[column], 4.35, step_name, ha="center", va="center", fontsize=10, weight="bold", color="#26343a")
    lane_positions = []
    for row, (component, color) in enumerate(zip(COMPONENTS, COLORS)):
        lane_y = 3.65 - row * 0.8
        axis.text(-0.12, lane_y, component, ha="left", va="center", fontsize=9, color=color, weight="bold")
        axis.plot([0.75, 3.35], [lane_y, lane_y], color="#c3cece", linewidth=2, zorder=0)
        for column, label in enumerate(STEPS[:3]):
            station_x = station_positions[column]
            axis.add_patch(Rectangle((station_x - 0.36, lane_y - 0.18), 0.72, 0.36, facecolor="#ffffff", edgecolor=color, linewidth=1.6))
            axis.text(station_x, lane_y, label, ha="center", va="center", fontsize=7, color="#304047")
            if column < 2:
                axis.annotate("", xy=(station_positions[column + 1] - 0.38, lane_y), xytext=(station_x + 0.38, lane_y), arrowprops={"arrowstyle": "->", "color": "#718080"})
        lane_positions.append(lane_y)

    assembly_y = 0.55
    assembly_x = station_positions[3]
    for lane_y in lane_positions:
        axis.annotate("", xy=(assembly_x - 0.42, assembly_y), xytext=(station_positions[2] + 0.35, lane_y), arrowprops={"arrowstyle": "->", "color": "#899697", "lw": 1})
    for column, label in enumerate(STEPS[3:], start=3):
        station_x = station_positions[column]
        axis.add_patch(Rectangle((station_x - 0.4, assembly_y - 0.2), 0.8, 0.4, facecolor="#ffffff", edgecolor="#436d69", linewidth=1.6))
        axis.text(station_x, assembly_y, label, ha="center", va="center", fontsize=8, color="#304047")
        if column < len(STEPS) - 1:
            axis.annotate("", xy=(station_positions[column + 1] - 0.42, assembly_y), xytext=(station_x + 0.42, assembly_y), arrowprops={"arrowstyle": "->", "color": "#718080"})
    qc_x = station_positions[1]
    axis.text(qc_x, -0.18, "QC rejects", ha="center", color="#a34843", fontsize=9, weight="bold")
    axis.annotate("", xy=(qc_x, -0.42), xytext=(qc_x, 0.0), arrowprops={"arrowstyle": "->", "color": "#c4514a", "lw": 1.8})
    axis.text(5.0, -0.18, "Bank rejects", ha="center", color="#a34843", fontsize=9, weight="bold")
    axis.annotate("", xy=(5.0, -0.42), xytext=(5.0, 0.0), arrowprops={"arrowstyle": "->", "color": "#c4514a", "lw": 1.8})
    token_artists = [Circle((0, 0), 0.11, color=COLORS[0], zorder=5) for _ in range(4)]
    for token_artist in token_artists:
        axis.add_patch(token_artist)
        token_artist.set_visible(False)
    counter = axis.text(0.1, -0.78, "Shipped: 0    Rejects: 0", fontsize=11, weight="bold", color="#26343a")
    fig.suptitle("Lithium-Ion Power Bank Production Line", fontsize=16, weight="bold", color="#203039", y=0.98)

    frames: List[Dict[str, object]] = []
    component_bins: List[Optional[Tuple[float, float, str]]] = [None] * len(COMPONENTS)
    random_source = random.Random(42)
    shipped_count = 0
    reject_count = 0
    make_x, qc_x, bin_x = station_positions[:3]

    def held_tokens() -> List[Tuple[float, float, str]]:
        return [token for token in component_bins if token is not None]

    def snapshot(tokens: List[Tuple[float, float, str]]) -> None:
        frames.append({"tokens": list(tokens), "shipped": shipped_count, "rejects": reject_count})

    def animate_move(
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
        color: str,
        stationary_tokens: List[Tuple[float, float, str]],
    ) -> None:
        for move_step in range(1, 5):
            progress = move_step / 4.0
            current_x = start_x + (end_x - start_x) * progress
            current_y = start_y + (end_y - start_y) * progress
            snapshot(stationary_tokens + [(current_x, current_y, color)])

    snapshot([])
    while shipped_count < 5:
        component_failed = False
        for lane_index, color in enumerate(COLORS):
            if component_bins[lane_index] is not None:
                continue
            lane_y = lane_positions[lane_index]
            animate_move(make_x, lane_y, qc_x, lane_y, color, held_tokens())
            if random_source.random() < 0.08:
                reject_count += 1
                for drop_step in range(1, 5):
                    drop_y = lane_y + (-0.55 - lane_y) * (drop_step / 4.0)
                    snapshot(held_tokens() + [(qc_x, drop_y, color)])
                snapshot(held_tokens())
                component_failed = True
                break
            animate_move(qc_x, lane_y, bin_x, lane_y, color, held_tokens())
            component_bins[lane_index] = (bin_x, lane_y, color)
            snapshot(held_tokens())

        if component_failed:
            continue

        converged_tokens: List[Tuple[float, float, str]] = []
        source_tokens = held_tokens()
        for move_step in range(1, 5):
            progress = move_step / 4.0
            converged_tokens = [
                (source_x + (assembly_x - source_x) * progress,
                 source_y + (assembly_y - source_y) * progress,
                 color)
                for source_x, source_y, color in source_tokens
            ]
            snapshot(converged_tokens)
        component_bins = [None] * len(COMPONENTS)

        if random_source.random() < 0.04:
            reject_count += 1
            bank_x = assembly_x
        else:
            animate_move(assembly_x, assembly_y, station_positions[4], assembly_y, "#9ba87c", [])
            if random_source.random() < 0.04:
                reject_count += 1
                bank_x = station_positions[4]
            else:
                animate_move(station_positions[4], assembly_y, station_positions[5], assembly_y, "#9ba87c", [])
                animate_move(station_positions[5], assembly_y, station_positions[6], assembly_y, "#9ba87c", [])
                shipped_count += 1
                snapshot([])
                continue

        for drop_step in range(1, 5):
            drop_y = assembly_y + (-0.55 - assembly_y) * (drop_step / 4.0)
            snapshot([(bank_x, drop_y, "#a34843")])
        snapshot([])

    def update(frame: Dict[str, object]):
        frame_tokens = frame["tokens"]
        for token_index, token_artist in enumerate(token_artists):
            if token_index < len(frame_tokens):
                token_x, token_y, token_color = frame_tokens[token_index]
                token_artist.center = (token_x, token_y)
                token_artist.set_facecolor(token_color)
                token_artist.set_visible(True)
            else:
                token_artist.set_visible(False)
        counter.set_text("Shipped: {}    Rejects: {}".format(frame["shipped"], frame["rejects"]))
        return tuple(token_artists) + (counter,)

    animation = FuncAnimation(fig, update, frames=frames, interval=100, blit=True, repeat=True)
    animation.save("powerbank_production_line.gif", writer=PillowWriter(fps=10))
    plt.close(fig)
    print("Saved powerbank_production_line.gif")


if __name__ == "__main__":
    main()