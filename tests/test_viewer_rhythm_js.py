"""Rhythm helpers (viewer/static/rhythm.js) under Node: heat scale, peak text, cell lookup."""
from tests.jsharness import run_js

def test_heat_scale_peak_text_and_cells():
    got = run_js("""
const grid = Array.from({length: 7}, () => Array(24).fill(0)); grid[0][10] = 4; grid[1][18] = 1;
out([R.heatMax(grid), R.heatMax(Array.from({length: 7}, () => Array(24).fill(0))), R.heatColor(0, 0), R.heatColor(0, 4), R.heatColor(4, 4), R.heatColor(1, 4),
     R.peakText('calls', {weekday: 1, hour: 10, count: 41}), R.peakText('messages', {weekday: 6, count: 3}), R.peakText('calls', null),
     R.cellAt(R.LEFT + 10 * R.CELL + 1, R.TOP + 1), R.cellAt(0, 0), R.cellAt(R.LEFT + 24 * R.CELL, R.TOP)]);
""", R="rhythm.js")
    assert got[:6] == [4, 0, "#ffffff", "rgb(241,245,249)", "rgb(29,78,216)", "rgb(135,162,233)"]
    assert got[6:9] == ["busiest: Tue 10:00, 41 calls", "busiest: Sun, 3 messages", "no calls"]
    assert got[9:] == [{"weekday": 0, "hour": 10}, None, None]
