# -*- coding: utf-8 -*-
"""Generic helpers for the crypto-style tasks (UTF-8 bytes, base64 ciphertext).

Supports Affine, Vigenere (known-plaintext/crib), Columnar transposition and
delegates Hill to hill_solver. Returns the first plaintext that looks like
readable Chinese UTF-8 text.
"""
import base64
import itertools
import math
import re
import time


_COMMON_CACHE = None
_CHAR_LOG = {}


def _common_chars():
    global _COMMON_CACHE
    if _COMMON_CACHE is not None:
        return _COMMON_CACHE
    common = set()
    try:
        import math
        p = r"D:\tools\Anaconda\Lib\site-packages\jieba\dict.txt"
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and len(parts[0]) == 1:
                    try:
                        f = int(parts[1])
                    except Exception:
                        continue
                    if f >= 80:
                        common.add(parts[0])
                    if "\u4e00" <= parts[0] <= "\u9fff":
                        _CHAR_LOG[parts[0]] = math.log(f + 1)
    except Exception:
        pass
    _COMMON_CACHE = common
    return common


def _cjk_ok(text, min_ratio=0.12):
    if not text:
        return False
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    if cjk < 4:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\n\r\t")
    if printable < len(text) * 0.85:
        return False
    if cjk < len(text) * min_ratio:
        return False
    common = _common_chars()
    if not common:
        return True
    hits = sum(1 for ch in text if ch in common)
    if (hits / float(cjk)) < 0.72:
        return False
    if _CHAR_LOG:
        vals = [_CHAR_LOG.get(ch, 0.0) for ch in text if "一" <= ch <= "鿿"]
        if vals and (sum(vals) / len(vals)) < 8.80:
            return False
    return True


def _try_decode(raw):
    for enc in ("utf-8",):
        try:
            t = raw.decode(enc)
        except Exception:
            continue
        # strip PKCS#7 style trailing control bytes when present
        t2 = t.rstrip("\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\x0c\r\x0e\x0f\x10")
        if _cjk_ok(t2):
            return t2
    return None


def parse_crypto_prompt(text):
    m = re.search(r"密文[：:]\s*([A-Za-z0-9+/=\s]+)", text)
    if not m:
        return None, ""
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", m.group(1)))
    except Exception:
        return None, ""
    mq = re.search(r"问题[：:]\s*(.+)", text, re.S)
    question = mq.group(1).strip() if mq else ""
    return raw, question


def solve_affine(raw, max_seconds=5.0):
    start = time.time()
    n = len(raw)
    for a in range(1, 256, 2):
        try:
            ai = pow(a, -1, 256)
        except Exception:
            continue
        # quick decrypt all bytes for this a and try each b
        # precompute inv*a table per byte
        for b in range(256):
            if time.time() - start > max_seconds:
                return None
            out = bytearray(n)
            for i, c in enumerate(raw):
                out[i] = ((c - b) * ai) & 255
            t = _try_decode(bytes(out))
            if t:
                return t
    return None


def _crib_candidates(question):
    try:
        from hill_solver import _crib_variants
    except Exception:
        _crib_variants = None
    cands = []
    seen = set()
    if _crib_variants:
        try:
            for c in _crib_variants(question):
                if len(c.encode("utf-8")) >= 6 and c not in seen:
                    seen.add(c)
                    cands.append(c)
        except Exception:
            pass
    # a few short generic fragments from the question itself
    q = re.sub(r"[？?！!。\s]+$", "", (question or "").strip())
    parts = [q] + [p for p in re.split(r"[，。！？；：、,.!?;:\s]+", q) if len(p) >= 4]
    for part in parts:
        if len(part.encode("utf-8")) >= 6 and part not in seen:
            seen.add(part)
            cands.append(part)
    # sliding substrings catch partial paraphrases used in plaintext
    for part in parts:
        for L in (6, 5, 4, 7, 8, 9, 10, 12):
            if len(part) >= L:
                for i in range(0, len(part) - L + 1):
                    sub = part[i:i + L]
                    if len(sub.encode("utf-8")) >= 6 and sub not in seen:
                        seen.add(sub)
                        cands.append(sub)
    return cands


def solve_vigenere_utf8(raw, max_seconds=10.0):
    """Recover a repeating-key Vigenere cipher using Chinese UTF-8 byte structure."""
    start = time.time()
    n = len(raw)
    lead = set(range(224, 240))       # E0-EF
    cont = set(range(128, 192))       # 80-BF
    for L in range(1, min(40, n) + 1):
        if time.time() - start > max_seconds:
            return None
        choices = []
        possible = True
        for r in range(L):
            # intersect allowed key shifts for all positions in this residue class
            ks = None
            for i in range(r, n, L):
                allowed = lead if (i % 3 == 0) else cont
                c = raw[i]
                cur = {(c - p) & 255 for p in allowed}
                ks = cur if ks is None else (ks & cur)
                if not ks:
                    possible = False
                    break
            if not possible:
                break
            choices.append(sorted(ks))
        if not possible:
            continue
        def try_choices(chsets):
            combos = 1
            for ch in chsets:
                combos *= max(1, len(ch))
                if combos > 250000:
                    return None
            if combos == 0:
                return None
            for key in itertools.product(*chsets):
                out = bytes((raw[i] - key[i % L]) & 255 for i in range(n))
                t = _try_decode(out)
                if t:
                    return t
                if time.time() - start > max_seconds:
                    return None
            return None
        pchoices = [[k for k in ch if 32 <= k < 127] for ch in choices]
        if all(pchoices):
            t = try_choices(pchoices)
            if t:
                return t
        t = try_choices(choices)
        if t:
            return t
        if time.time() - start > max_seconds:
            return None
    return None


def solve_vigenere(raw, question, max_seconds=12.0):
    start = time.time()
    n = len(raw)
    # structural attack first (no need for a crib)
    if time.time() - start < max_seconds:
        t = solve_vigenere_utf8(raw, max_seconds=min(4.0, max_seconds))
        if t:
            return t
    cands = _crib_candidates(question)
    for phrase in cands:
        pb = phrase.encode("utf-8")
        Lpb = len(pb)
        if Lpb < 6 or Lpb > n:
            continue
        for j in range(0, n - Lpb + 1):
            if time.time() - start > max_seconds:
                return None
            ks = [(raw[j + i] - pb[i]) & 255 for i in range(Lpb)]
            maxL = min(32, Lpb // 2)
            for L in range(1, maxL + 1):
                ok = True
                for i in range(L, Lpb):
                    if ks[i] != ks[i % L]:
                        ok = False
                        break
                if not ok:
                    continue
                key = ks[:L]
                out = bytearray(n)
                for i, c in enumerate(raw):
                    out[i] = (c - key[(i - j) % L]) & 255
                t = _try_decode(bytes(out))
                if t:
                    return t
    # try common keyword-derived keys if the question suggests one
    for kw in re.findall(r"[A-Za-z]{3,20}", question or ""):
        for L in range(1, min(len(kw), 16) + 1):
            key = kw[:L].encode("utf-8")
            out = bytes((c - key[i % L]) & 255 for i, c in enumerate(raw))
            t = _try_decode(out)
            if t:
                return t
    return None


def _columnar_decrypt(raw, k, order):
    """order is a permutation giving read order: column sequence order[0], order[1], ..."""
    n = len(raw)
    base, rem = divmod(n, k)
    cols = [None] * k
    pos = 0
    for c in order:
        ln = base + (1 if c < rem else 0)
        cols[c] = raw[pos:pos + ln]
        pos += ln
    out = bytearray()
    for r in range(base + (1 if rem else 0)):
        for c in range(k):
            if r < len(cols[c]):
                out.append(cols[c][r])
    return bytes(out)


def solve_columnar(raw, max_seconds=15.0):
    start = time.time()
    n = len(raw)
    for k in range(2, 10):
        if time.time() - start > max_seconds:
            return None
        # prune: too large factorial for slow python; keep up to 9 with time check
        for order in itertools.permutations(range(k)):
            if time.time() - start > max_seconds:
                return None
            pt = _columnar_decrypt(raw, k, order)
            t = _try_decode(pt)
            if t:
                return t
    return None


def solve_prompt(prompt_text, max_seconds=25.0):
    raw, question = parse_crypto_prompt(prompt_text or "")
    if not raw:
        return []
    start = time.time()
    results = []
    # 1) Affine is cheap and common
    try:
        t = solve_affine(raw, max_seconds=min(4.0, max_seconds))
        if t:
            return [{"algo": "affine", "text": t}]
    except Exception:
        pass
    # 2) Hill (known-plaintext crib)
    try:
        import hill_solver
        res = hill_solver.solve_hill_prompt(prompt_text, max_seconds=min(8.0, max(0.1, max_seconds - (time.time() - start))))
        if res:
            return [{"algo": "hill", "text": res[0].get("text", "")}]
    except Exception:
        pass
    # 3) Vigenere with crib
    if time.time() - start < max_seconds:
        try:
            t = solve_vigenere(raw, question, max_seconds=min(10.0, max_seconds - (time.time() - start)))
            if t:
                return [{"algo": "vigenere", "text": t}]
        except Exception:
            pass
    # 4) Columnar (small key length brute force)
    if time.time() - start < max_seconds:
        try:
            t = solve_columnar(raw, max_seconds=max(0.1, max_seconds - (time.time() - start)))
            if t:
                return [{"algo": "columnar", "text": t}]
        except Exception:
            pass
    return results


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "prompt.txt"
    txt = open(p, encoding="utf-8").read()
    res = solve_prompt(txt)
    if res:
        print("ALGO", res[0]["algo"])
        print(res[0]["text"])
    else:
        print("NO_HIT")
