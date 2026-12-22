"""主題配色的 WCAG 對比：讀 app.css 的 oklch 值，亮暗兩個主題都要過。

文字 4.5:1、欄位框線與圖表顏色 3:1（WCAG 2.2 的 1.4.3 與 1.4.11）。
改了 app.css 的顏色，這個測試會告訴你哪一組不夠。
"""

import math
import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "backoffice/interfaces/web/static_src/app.css"
OKLCH = re.compile(r"--([\w-]+):\s*oklch\(([\d.]+)%\s+([\d.]+)\s+([\d.]+)\)")


def _srgb(lightness: float, chroma: float, hue: float) -> tuple[float, float, float]:
    """oklch → sRGB（0–1），超出色域的直接截掉，和瀏覽器的結果差不到 0.1 的對比。"""
    L = lightness / 100
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    linear = (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )

    def encode(x: float) -> float:
        x = min(max(x, 0.0), 1.0)
        return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055

    return tuple(encode(v) for v in linear)  # type: ignore[return-value]


def _luminance(rgb) -> float:
    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(fg, bg) -> float:
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _themes() -> dict[str, dict[str, tuple[float, float, float]]]:
    text = CSS.read_text(encoding="utf-8")
    themes: dict[str, dict] = {}
    # DaisyUI 主題區塊
    for name, body in re.findall(r'name: "(shop-\w+)";(.*?)\n}', text, re.S):
        themes[name] = {k.removeprefix("color-"): _srgb(*map(float, v)) for k, *v in OKLCH.findall(body)}
    # 用途色（--bo-*）
    for theme in ("shop-light", "shop-dark"):
        body = text.split(f'[data-theme="{theme}"] {{', 1)[1].split("}", 1)[0]
        themes[theme].update({k: _srgb(*map(float, v)) for k, *v in OKLCH.findall(body)})
    return themes


THEMES = _themes()

SOLID = ("primary", "secondary", "neutral", "info", "success", "warning", "error")
TEXT_PAIRS = [
    ("base-content", "base-100"),
    ("base-content", "base-200"),
    ("bo-muted", "base-100"),
    ("bo-muted", "base-200"),
    ("bo-warning-text", "base-100"),
    ("primary", "base-200"),  # 表格斑馬紋列上的連結
    *[(f"{k}-content", k) for k in SOLID],
    *[(k, "base-100") for k in ("primary", "secondary", "success", "error")],
    # 淡底徽章：字對淡底
    *[(f"bo-{k}-text", f"bo-{k}-soft") for k in ("success", "info", "error", "primary")],
    ("bo-warning-text-2", "bo-warning-soft"),
    ("accent-content", "accent"),
]
NON_TEXT_PAIRS = [
    ("bo-field", "base-100"),
    ("primary", "base-100"),
    ("bo-chart-2", "base-100"),
    ("bo-chart-3", "base-100"),
]


@pytest.mark.parametrize("theme", sorted(THEMES))
@pytest.mark.parametrize(("fg", "bg"), TEXT_PAIRS)
def test_text_contrast(theme, fg, bg):
    t = THEMES[theme]
    assert _ratio(t[fg], t[bg]) >= 4.5, f"{theme} {fg} on {bg}: {_ratio(t[fg], t[bg]):.2f}:1"


@pytest.mark.parametrize("theme", sorted(THEMES))
@pytest.mark.parametrize(("fg", "bg"), NON_TEXT_PAIRS)
def test_non_text_contrast(theme, fg, bg):
    t = THEMES[theme]
    assert _ratio(t[fg], t[bg]) >= 3.0, f"{theme} {fg} on {bg}: {_ratio(t[fg], t[bg]):.2f}:1"


def test_no_faded_text_classes():
    """次要文字用 text-muted，不要再用 text-base-content/60 這種透明度（亮色只有 4.2:1）。"""
    root = CSS.parents[1] / "templates"
    bad = [
        str(p.relative_to(root))
        for p in root.rglob("*.html")
        if re.search(r"text-base-content/(30|40|50|60)\b", p.read_text(encoding="utf-8"))
    ]
    assert bad == []


def test_template_comments_fit_on_one_line():
    """Django 的 {# #} 只能寫一行；跨行會原樣印在頁面上（徽章旁出現整段註解，手機版面被撐開）。"""
    root = CSS.parents[1] / "templates"
    bad = [
        f"{p.relative_to(root)}:{n}"
        for p in root.rglob("*.html")
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if "{#" in line and "#}" not in line.split("{#", 1)[1]
    ]
    assert bad == [], "跨行註解請改用 {% comment %}"
