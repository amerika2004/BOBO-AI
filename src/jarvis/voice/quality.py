"""Shared Russian speech preparation and conservative waveform finishing."""
import re

# Forms for one, two to four, and other integer quantities.
_UNITS = {
    "ГБ": ("гигабайт", "гигабайта", "гигабайт"),
    "МБ": ("мегабайт", "мегабайта", "мегабайт"),
    "КБ": ("килобайт", "килобайта", "килобайт"),
    "ГГц": ("гигагерц", "гигагерца", "гигагерц"),
    "МГц": ("мегагерц", "мегагерца", "мегагерц"),
    "кГц": ("килогерц", "килогерца", "килогерц"),
    "Гц": ("герц", "герца", "герц"),
    "%": ("процент", "процента", "процентов"),
    "°C": ("градус Цельсия", "градуса Цельсия", "градусов Цельсия"),
    "°С": ("градус Цельсия", "градуса Цельсия", "градусов Цельсия"),
    "с": ("секунда", "секунды", "секунд"),
    "мин": ("минута", "минуты", "минут"),
    "ч": ("час", "часа", "часов"),
}
_UNIT_RE = re.compile(r"(?<![\w.,])(-?\d+(?:[.,]\d+)?)\s*(" +
                      "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True)) + r")(?!\w)")
_ABBR = {"BoboAI": "Бобо эй ай", "CPU": "си пи ю", "GPU": "джи пи ю",
         "API": "эй пи ай", "RAM": "оперативная память", "XTTS": "икс ти ти эс"}

def _number(value, feminine=False):
    from num2words import num2words
    if "," in value or "." in value:
        # Decimal strings preserve trailing fractional digits.
        whole, fraction = re.split(r"[.,]", value)
        if len(fraction) > 6:
            return value
        sign = "минус " if whole.startswith("-") else ""
        whole = str(abs(int(whole)))
        return sign + num2words(int(whole), lang="ru", gender="f") + (" целая " if int(whole) % 10 == 1 and int(whole) % 100 != 11 else " целых ") + num2words(
            int(fraction), lang="ru", gender="f") + " " + (
            ("десятая", "сотая", "тысячная", "десятитысячная", "стотысячная", "миллионная")[len(fraction)-1]
            if int(fraction) % 10 == 1 and int(fraction) % 100 != 11 else
            ("десятых", "сотых", "тысячных", "десятитысячных", "стотысячных", "миллионных")[len(fraction)-1])
    return num2words(int(value), lang="ru", **({"gender": "f"} if feminine else {}))

def prepare_text(text):
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "ссылка", text)
    text = re.sub(r"[*_\x60#]", "", text)
    def unit(match):
        value, symbol = match.groups()
        forms = _UNITS[symbol]
        if "." in value or "," in value:
            form = forms[1]
            if symbol == "с": form = "секунды"
            if symbol == "мин": form = "минуты"
        else:
            n = abs(int(value))
            idx = 2 if 11 <= n % 100 <= 14 else (0 if n % 10 == 1 else 1 if 2 <= n % 10 <= 4 else 2)
            form = forms[idx]
        return _number(value, symbol in ("с", "мин")) + " " + form
    text = _UNIT_RE.sub(unit, text)
    for key, spoken in _ABBR.items():
        text = re.sub(r"(?<!\w)" + re.escape(key) + r"(?!\w)", spoken, text, flags=re.IGNORECASE)
    def standalone(match):
        value = match.group()
        return _number(value) if len(value) <= 12 else value
    text = re.sub(r"(?<![\w.,])\d+(?:[.,]\d+)?(?!\w|[.,]\d)", standalone, text)
    return re.sub(r"\s+", " ", text).strip()

def finish_audio(audio, sample_rate):
    """Remove DC, trim excessive padding and level speech without hard clipping."""
    import numpy as np
    samples = np.asarray(audio, dtype=np.float32).reshape(-1).copy()
    if not samples.size or sample_rate < 8000:
        return samples
    samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
    samples -= float(samples.mean())
    peak = float(np.max(np.abs(samples)))
    if peak < 1e-5:
        return samples
    active = np.flatnonzero(np.abs(samples) > max(0.002, peak * 0.012))
    if active.size:
        start = max(0, int(active[0]) - int(sample_rate * 0.08))
        end = min(samples.size, int(active[-1]) + int(sample_rate * 0.16))
        samples = samples[start:end]
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    gain = min(2.0, 10 ** (-20 / 20) / max(rms, 1e-6))
    peak = float(np.max(np.abs(samples)))
    gain = min(gain, 0.92 / max(peak, 1e-6))
    samples *= gain
    fade = min(int(sample_rate * 0.008), samples.size // 2)
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        samples[:fade] *= ramp
        samples[-fade:] *= ramp[::-1]
    return samples
