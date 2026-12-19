"""Community equalizer profiles: read EqualizerAPO / AutoEq files and fit them to a headset's equalizer.

A headset like the G522 takes at most 10 peaking filters of ±6 dB. A community profile can use shelves,
more filters or bigger gains, so Hidra computes the curve the profile asks for, then searches the
10 peaking filters that come closest to it. The overall level is free: only the shape of the curve
matters, the volume knob takes care of the rest.
"""

from __future__ import annotations

import difflib
import json
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

try:
    import numpy as np
except ImportError:  # community equalizers are then unavailable, the rest of Hidra works
    np = None

AVAILABLE = np is not None
FS = 48000.0
GRID = np.geomspace(20, 20000, 240) if AVAILABLE else []

# Limits of the Logitech Centurion equalizer (G522, G PRO X 2…)
MAX_BANDS = 10
GAIN_MIN, GAIN_MAX, GAIN_STEP = -6.0, 6.0, 0.05
Q_MIN, Q_MAX, Q_STEP = 0.25, 7.0, 1 / 32
F_MIN, F_MAX = 20.0, 20000.0
DEFAULT_FREQS = [20, 50, 125, 250, 500, 1000, 2500, 5000, 10000, 20000]
DEFAULT_Q = 22 / 32

CONFIG_DIR = Path.home() / ".config" / "hidra" / "eq"
CACHE_DIR = Path.home() / ".cache" / "hidra"


@dataclass
class Filter:
    kind: str  # "PK", "LS" or "HS"
    freq: float
    gain: float
    q: float


@dataclass
class Parsed:
    filters: list[Filter] = field(default_factory=list)
    graphic: list[tuple[float, float]] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ filters
def _biquad_db(b, a, f):
    w = 2 * np.pi * np.asarray(f) / FS
    z = np.exp(-1j * w)
    h = (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return 20 * np.log10(np.maximum(np.abs(h), 1e-9))


def filter_db(flt: Filter, f=GRID):
    """Magnitude response in dB (RBJ audio EQ cookbook, as EqualizerAPO computes it)."""
    A = 10 ** (flt.gain / 40)
    w0 = 2 * np.pi * min(flt.freq, FS * 0.49) / FS
    cw, alpha = np.cos(w0), np.sin(w0) / (2 * max(flt.q, 1e-3))
    if flt.kind == "PK":
        b = (1 + alpha * A, -2 * cw, 1 - alpha * A)
        a = (1 + alpha / A, -2 * cw, 1 - alpha / A)
    else:
        s = 2 * np.sqrt(A) * alpha
        if flt.kind == "LS":
            b = (A * ((A + 1) - (A - 1) * cw + s), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - s))
            a = ((A + 1) + (A - 1) * cw + s, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - s)
        else:
            b = (A * ((A + 1) + (A - 1) * cw + s), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - s))
            a = ((A + 1) - (A - 1) * cw + s, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - s)
    return _biquad_db(b, a, f)


def response(filters, f=GRID):
    out = np.zeros(len(f))
    for flt in filters:
        out += filter_db(flt, f)
    return out


# ------------------------------------------------------------------ parsing
_KINDS = {"PK": "PK", "PEQ": "PK", "MODAL": "PK", "LS": "LS", "LSC": "LS", "LSQ": "LS", "LOWSHELF": "LS",
          "HS": "HS", "HSC": "HS", "HSQ": "HS", "HIGHSHELF": "HS"}
_NUM = r"([-+]?\d+(?:[.,]\d+)?)"


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def parse(text: str) -> Parsed:
    """Read an EqualizerAPO / AutoEq profile: 'Filter n: ON PK Fc … Gain … Q …' lines or a 'GraphicEQ:' line."""
    p = Parsed()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        low = line.lower()
        if low.startswith("graphiceq:"):
            for pair in line.split(":", 1)[1].split(";"):
                parts = pair.replace(",", ".").split()
                if len(parts) == 2:
                    try:
                        p.graphic.append((float(parts[0]), float(parts[1])))
                    except ValueError:
                        pass
            continue
        if not low.startswith("filter"):
            continue
        m = re.match(r"filter\s*\d*\s*:\s*(on|off)\s+(\w+)(.*)", line, re.I)
        if not m:
            continue
        if m.group(1).lower() == "off":
            continue
        kind = _KINDS.get(m.group(2).upper())
        rest = m.group(3)
        fc = re.search(r"fc\s*" + _NUM + r"\s*(k?)hz", rest, re.I)
        gain = re.search(r"gain\s*" + _NUM, rest, re.I)
        q = re.search(r"\bq\s*" + _NUM, rest, re.I)
        bw = re.search(r"\bbw\s*(?:oct)?\s*" + _NUM, rest, re.I)
        if kind is None or fc is None or gain is None:
            p.ignored.append(m.group(2).upper())
            continue
        freq = _num(fc.group(1)) * (1000 if fc.group(2) else 1)
        if q:
            qv = _num(q.group(1))
        elif bw:  # bandwidth in octaves
            n = _num(bw.group(1))
            qv = np.sqrt(2 ** n) / (2 ** n - 1)
        else:
            qv = 0.707 if kind != "PK" else 1.0
        p.filters.append(Filter(kind, freq, _num(gain.group(1)), float(qv)))
    if not p.filters and not p.graphic:
        raise ValueError("Aucun filtre reconnu. Hidra lit les profils EqualizerAPO / AutoEq "
                         "(« Filter 1: ON PK Fc 100 Hz Gain 3 dB Q 1 ») et les lignes « GraphicEQ: ».")
    return p


def target_curve(p: Parsed, f=GRID):
    if p.filters:
        return response(p.filters, f)
    pts = sorted(p.graphic)
    xs = np.log10([x for x, _ in pts])
    return np.interp(np.log10(f), xs, [y for _, y in pts])


# ------------------------------------------------------------------ fitting
@dataclass
class Fit:
    bands: list[Filter]
    target: np.ndarray  # asked curve, shifted by the free level
    result: np.ndarray  # what the headset will play
    rms: float
    level: float  # dB removed from the asked curve


def _weights(f):
    # the ear barely hears above 14 kHz and measurements are unreliable there
    return np.where(f > 14000, 0.25, 1.0) * np.where(f < 30, 0.5, 1.0)


def _clamp(v):
    n = len(v) // 3
    v[:n] = np.clip(v[:n], np.log(F_MIN), np.log(F_MAX))
    v[n:2 * n] = np.clip(v[n:2 * n], GAIN_MIN, GAIN_MAX)
    v[2 * n:3 * n] = np.clip(v[2 * n:3 * n], np.log(Q_MIN), np.log(Q_MAX))
    return v


def _filters(v):
    n = len(v) // 3
    return [Filter("PK", float(np.exp(v[i])), float(v[n + i]), float(np.exp(v[2 * n + i]))) for i in range(n)]


def _model(v, f=GRID):
    return response(_filters(v), f)


def _solve(target, v0, iters=60):
    """Levenberg-Marquardt over (log freq, gain, log Q) of every band; the level offset is solved exactly."""
    w = _weights(GRID)
    sw = np.sqrt(w)

    def residual(v):
        m = _model(v)
        off = np.sum(w * (target - m)) / np.sum(w)
        return sw * (m + off - target), off

    v = _clamp(np.array(v0, dtype=float))
    r, _off = residual(v)
    cost, lam = float(r @ r), 1e-2
    for _ in range(iters):
        J = np.empty((len(r), len(v)))
        for k in range(len(v)):
            d = np.zeros_like(v)
            d[k] = 1e-4
            J[:, k] = (residual(v + d)[0] - r) / 1e-4
        JtJ, Jtr = J.T @ J, J.T @ r
        improved = False
        for _try in range(8):
            step = np.linalg.solve(JtJ + lam * np.diag(np.diag(JtJ) + 1e-6), -Jtr)
            nv = _clamp(v + step)
            nr, _ = residual(nv)
            nc = float(nr @ nr)
            if nc < cost:
                v, r, cost, lam, improved = nv, nr, nc, max(lam / 3, 1e-6), True
                break
            lam *= 4
        if not improved or cost < 1e-6:
            break
    return v, cost


def _start_points(p: Parsed, target):
    n = MAX_BANDS
    starts = []
    # 1. the device's own bands
    starts.append([*np.log(DEFAULT_FREQS), *([0.0] * n), *([np.log(DEFAULT_Q)] * n)])
    # 2. the profile's own filters, shelves turned into wide peaks
    if p.filters:
        fl = []
        for flt in sorted(p.filters, key=lambda x: -abs(x.gain))[:n]:
            if flt.kind == "LS":
                fl.append((flt.freq * 0.45, flt.gain, 0.5))
            elif flt.kind == "HS":
                fl.append((min(flt.freq * 2.2, F_MAX), flt.gain, 0.5))
            else:
                fl.append((flt.freq, flt.gain, flt.q))
        fill = [fq for fq in DEFAULT_FREQS if all(abs(np.log(fq / x[0])) > 0.5 for x in fl)]
        while len(fl) < n:
            fl.append((fill.pop(0) if fill else 1000.0, 0.0, DEFAULT_Q))
        starts.append([*np.log([x[0] for x in fl]), *[x[1] for x in fl], *np.log([x[2] for x in fl])])
    # 3. peaks placed where the curve bends most
    curv = np.abs(np.gradient(np.gradient(target)))
    idx = sorted(np.argsort(curv)[::-1][:n])
    starts.append([*np.log(GRID[idx]), *np.clip(target[idx] - np.median(target), GAIN_MIN, GAIN_MAX),
                   *([np.log(1.0)] * n)])
    return starts


def _quantize(flt: Filter) -> Filter:
    return Filter("PK", float(round(min(max(flt.freq, F_MIN), F_MAX))),
                  float(np.clip(round(flt.gain / GAIN_STEP) * GAIN_STEP, GAIN_MIN, GAIN_MAX)),
                  float(np.clip(round(flt.q / Q_STEP) * Q_STEP, Q_MIN, Q_MAX)))


def fit(p: Parsed) -> Fit:
    target = target_curve(p)
    best = None
    for v0 in _start_points(p, target):
        v, cost = _solve(target, v0)
        if best is None or cost < best[1]:
            best = (v, cost)
    bands = sorted((_quantize(b) for b in _filters(best[0])), key=lambda b: b.freq)
    bands = [b for b in bands if abs(b.gain) >= GAIN_STEP]
    result = response(bands)
    w = _weights(GRID)
    level = float(np.sum(w * (target - result)) / np.sum(w))
    shifted = target - level
    rms = float(np.sqrt(np.sum(w * (result - shifted) ** 2) / np.sum(w)))
    return Fit(bands, shifted, result, rms, level)


def device_arg(bands: list[Filter]) -> str:
    """The --parametric-equalizer argument of HeadsetControl."""
    return ";".join(f"{b.freq:.0f},{b.gain:.2f},{b.q:.4f},peaking" for b in bands) or "reset"


# ------------------------------------------------------------------ saved profiles
def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:60] or "egaliseur"


def save_profile(name: str, source: str, bands: list[Filter]) -> str:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    slug = _slug(name)
    (CONFIG_DIR / f"{slug}.json").write_text(json.dumps(
        {"name": name, "source": source, "bands": [[b.freq, b.gain, b.q] for b in bands]}, ensure_ascii=False))
    return slug


def load_profiles() -> list[dict]:
    out = []
    for path in sorted(CONFIG_DIR.glob("*.json")) if CONFIG_DIR.is_dir() else []:
        try:
            d = json.loads(path.read_text())
            d["slug"] = path.stem
            d["bands"] = [Filter("PK", *b) for b in d["bands"]]
            out.append(d)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def delete_profile(slug: str):
    (CONFIG_DIR / f"{slug}.json").unlink(missing_ok=True)


# ------------------------------------------------------------------ AutoEq database
AUTOEQ_RAW = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/"
_ENTRY = re.compile(r"^- \[(.+?)\]\(\./(.+?)\) by (.+)$")


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "hidra"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def autoeq_index() -> list[tuple[str, str, str]]:
    """(name, path, source) of every AutoEq result; the index is cached for a week."""
    cache = CACHE_DIR / "autoeq-index.md"
    if not cache.is_file() or time.time() - cache.stat().st_mtime > 7 * 86400:
        text = _get(AUTOEQ_RAW + "INDEX.md")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(text)
    out = []
    for line in cache.read_text().splitlines():
        m = _ENTRY.match(line.strip())
        if m:
            out.append((m.group(1), m.group(2), m.group(3)))
    return out


def _norm(s: str) -> str:
    """Lowercase letters and digits only: "G PRO X 2" and "gprox2" compare equal."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def autoeq_search(entries, query: str, limit=60):
    """Entries whose name contains every word of the query, spaces and punctuation ignored."""
    words = [w for w in (_norm(w) for w in query.split()) if w]
    if not words:
        return []
    joined = "".join(words)
    seen, out = set(), []
    for e in entries:
        n = _norm(e[0])
        if (joined in n or all(w in n for w in words)) and (e[0], e[2]) not in seen:
            seen.add((e[0], e[2]))
            out.append(e)
    def model(name):
        parts = name.split(maxsplit=1)
        return _norm(parts[1] if len(parts) > 1 else name)

    out.sort(key=lambda e: (joined not in _norm(e[0]), not model(e[0]).startswith(joined), len(e[0])))
    return out[:limit]


def autoeq_close(entries, query: str, limit=8):
    """Models that look like the query (typos, other sizes of the same family), best first.

    The model is compared without its brand, and models of the brand named in the query (or, for a
    "G…" model, Logitech) come first.
    """
    words = [w for w in (_norm(w) for w in query.split()) if w]
    if not words:
        return []
    brands = {_norm(e[0].split()[0]) for e in entries}
    brand = next((w for w in words if w in brands), None)
    if brand is None:  # a misspelt brand ("sennheizer")
        for w in words:
            close = difflib.get_close_matches(w, brands, n=1, cutoff=0.8)
            if close and len(w) >= 4:
                words = [close[0] if x == w else x for x in words]
                brand = close[0]
                break
    model_words = [w for w in words if w != brand]
    if brand is None and model_words and re.fullmatch(r"g\d+.*|gpro.*", model_words[0]):
        brand = "logitech"
    q = "".join(model_words) or "".join(words)
    best = {}
    for e in entries:
        parts = e[0].split(maxsplit=1)
        model = _norm(parts[1] if len(parts) > 1 else parts[0])
        score = difflib.SequenceMatcher(None, q, model[: len(q) + 4]).ratio()
        if brand and _norm(parts[0]) == brand:
            score += 0.25
        if score >= 0.6 and score > best.get(e[0], (0, None))[0]:
            best[e[0]] = (score, e)
    ranked = sorted(best.values(), key=lambda x: -x[0])
    return [e for _s, e in ranked[:limit]]


def autoeq_profile(path: str) -> str:
    name = urllib.parse.unquote(path.rstrip("/").rsplit("/", 1)[-1])
    return _get(AUTOEQ_RAW + path + "/" + urllib.parse.quote(f"{name} ParametricEQ.txt"))
