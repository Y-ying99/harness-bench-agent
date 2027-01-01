# -*- coding: utf-8 -*-
"""Helper for Hill cipher tasks: known-plaintext (crib) attack on UTF-8 byte blocks.

The task prompt contains a base64 ciphertext and a question whose wording
usually overlaps the plaintext. This module tries every block size and every
16+ byte window of the question as a crib against every block position, recovers
the n x n key matrix mod 256, decrypts the full message and returns the plaintext.
"""
import base64
import math
import re


def _inv_mod(a, mod):
    try:
        return pow(int(a) % mod, -1, mod)
    except Exception:
        return None


def mat_inv(M, mod=256):
    n = len(M)
    A = [[int(M[i][j]) % mod for j in range(n)] + [1 if i == j else 0 for j in range(n)] for i in range(n)]
    for col in range(n):
        piv = None
        for r in range(col, n):
            if math.gcd(int(A[r][col]), mod) == 1:
                piv = r
                break
        if piv is None:
            return None
        A[col], A[piv] = A[piv], A[col]
        inv = _inv_mod(A[col][col], mod)
        A[col] = [(x * inv) % mod for x in A[col]]
        for r in range(n):
            if r != col and A[r][col] % mod:
                f = int(A[r][col]) % mod
                A[r] = [(A[r][k] - f * A[col][k]) % mod for k in range(2 * n)]
    return [[A[i][j + n] for j in range(n)] for i in range(n)]


def _matmul(A, B, mod=256):
    n = len(A)
    return [[sum(A[i][k] * B[k][j] for k in range(n)) % mod for j in range(n)] for i in range(n)]


def _decrypt_blocks(blocks, Kin, mod=256):
    out = bytearray()
    n = len(Kin)
    for blk in blocks:
        for i in range(n):
            row = Kin[i]
            out.append(sum(row[k] * blk[k] for k in range(n)) % mod)
    return bytes(out)


def _valid_text(text):
    if not text:
        return False
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return cjk >= max(3, len(text) * 0.2)


def try_crib(cipher_bytes, phrase, n, mod=256, max_hits=3):
    pb = phrase.encode("utf-8")
    if len(pb) < n * n or len(cipher_bytes) < n * n:
        return []
    nb = len(cipher_bytes) // n
    blocks = [list(cipher_bytes[i * n:(i + 1) * n]) for i in range(nb)]
    hits = []
    for o in range(0, len(pb) - n * n + 1):
        P = [[pb[o + k * n + i] for k in range(n)] for i in range(n)]
        Pinv = mat_inv(P, mod)
        if Pinv is None:
            continue
        for j in range(0, nb - n + 1):
            C = [[blocks[j + k][i] for k in range(n)] for i in range(n)]
            K = _matmul(C, Pinv, mod)
            Kin = mat_inv(K, mod)
            if Kin is None:
                continue
            # quick UTF-8 sanity check on first few blocks
            preview = _decrypt_blocks(blocks[: min(nb, 8)], Kin, mod)
            s0 = preview.decode("utf-8", errors="ignore")
            if sum(1 for ch in s0 if "\u4e00" <= ch <= "\u9fff") < 2:
                continue
            raw = _decrypt_blocks(blocks, Kin, mod)
            try:
                text = raw.decode("utf-8")
            except Exception:
                text = raw.decode("utf-8", errors="replace")
            if _valid_text(text):
                hits.append({"n": n, "offset": o, "block": j, "text": text})
                if len(hits) >= max_hits:
                    return hits
    return hits


def _crib_variants(question):
    """Generate plausible plaintext phrases from the question (synonyms/pronouns)."""
    qclean = re.sub(r"[？?！!。\s]+$", "", question.strip())
    base_parts = [qclean] + [p for p in re.split(r"[，。！？；：、,.!?;:\s]+", qclean) if len(p) >= 4]
    variants = []
    seen = set()

    def add(s):
        s = s.strip()
        if len(s.encode("utf-8")) >= 12 and s not in seen:
            seen.add(s)
            variants.append(s)

    for p in base_parts:
        add(p)
    # one or two word substitutions typical for question generation from a document
    repl = [
        ("工作人员", "我们"),
        ("工作人员", "我"),
        ("工作人员", "大家"),
        ("工作人员", "镇干部"),
        ("工作人员", "工作人员们"),
        ("客户", "我们"),
        ("银行", "我行"),
        ("公司", "我公司"),
        ("订购", "采购"),
        ("订购", "购买"),
        ("采购", "订购"),
        ("购买", "采购"),
        ("列了", "列明"),
        ("列了", "列出"),
        ("列了", "写着"),
        ("送货单", "发货单"),
        ("试办", "试点"),
        ("试办", "试行"),
        ("托育补贴", "托育补助"),
        ("托育补贴", "育儿补贴"),
        ("抽取", "随机抽取"),
        ("抽取", "抽选"),
        ("多少", "几"),
        ("已", "已经"),
        ("将", "把"),
        ("新一轮", ""),
        ("了", ""),
        ("的", ""),
    ]
    for p in base_parts:
        for a, b in repl:
            if a in p:
                add(p.replace(a, b))
                for c, d in repl:
                    if c in p and c != a:
                        add(p.replace(a, b).replace(c, d))
        # strip leading/trailing connective words occasionally appearing only in the question
        for pre in ("请问", "据悉", "其中", "目前"):
            if p.startswith(pre):
                add(p[len(pre):])
        for lead in ("办公室同事们，关于", "各位同事，关于", "各位同事，", "关于", "接", "根据"):
            add(lead + p)
    # template-style boilerplate around company/product terms in the question
    m = re.search(r"(.+?)(?:订购|采购|购买|购进)(的)?(第[一二三四五六七八九十0-9]+批|首批|第二批|第2批)([^，。？！?？有在的已共多少几]{2,12})", qclean)
    if m:
        company = m.group(1).strip("，。；、 ")
        batch = m.group(3)
        product = m.group(4).strip()
        for tpl in [
            "{c}采购部各位同事",
            "{c}采购部",
            "{c}采购部各位同事，贵司订购的{b}{p}",
            "{c}采购部各位同事，贵司订购的{b}{p}已于昨日送抵",
            "贵司订购的{b}{p}",
            "{c}订购的{b}{p}",
            "{c}采购的{b}{p}",
            "关于{c}{b}{p}",
        ]:
            add(tpl.format(c=company, b=batch, p=product))
    # template-style phrases for "X的Y实际/共..." questions
    m2 = re.search(r"^(.*?)的(.+?)(?:实际|一共|共计|共|有|多少|几|在|已|被|从|$)", qclean)
    if m2:
        a = m2.group(1).strip("，。；、 ")
        b = m2.group(2).strip("，。；、 ")
        if len(a) <= 12 and len(b) <= 14:
            for tpl in [
                "从{a}转来的{b}",
                "从{a}转来的那批{b}",
                "{a}转来的{b}",
                "{a}转来的那批{b}",
                "{a}的{b}",
                "关于{a}的{b}",
                "关于{a}{b}",
                "昨天你来电问{a}那批{b}",
                "{a}来的{b}",
                "各位同事，{a}的{b}",
                "县邮务处的同事们，停火后从{a}转来的那批{b}",
                "县邮务处的同事们，停火后从{a}转来的{b}",
            ]:
                add(tpl.format(a=a, b=b))
    # sliding windows of question clauses: questions often paraphrase only part of a sentence
    for p in base_parts:
        for L in (6, 5, 4, 7, 8, 9, 10, 12):
            if len(p) >= L:
                for i in range(0, len(p) - L + 1):
                    add(p[i:i + L])
    return variants


def solve_hill_prompt(prompt_text, ns=(4, 2, 3, 5, 6, 8), max_seconds=None):
    """Return list of successful decryptions: dict(n, offset, block, text)."""
    m = re.search(r"密文[：:]\s*([A-Za-z0-9+/=\s]+)", prompt_text)
    if not m:
        return []
    b64 = re.sub(r"\s+", "", m.group(1))
    cipher = base64.b64decode(b64)
    mq = re.search(r"问题[：:]\s*(.+)", prompt_text, re.S)
    question = mq.group(1).strip() if mq else ""
    candidates = _crib_variants(question)
    results = []
    start = __import__("time").time()
    for n in ns:
        if len(cipher) % n != 0:
            continue
        for ph in candidates:
            if max_seconds and __import__("time").time() - start > max_seconds:
                return results
            hits = try_crib(cipher, ph, n)
            if hits:
                results.extend(hits)
                return results
    return results


if __name__ == "__main__":
    import sys

    p = sys.argv[1] if len(sys.argv) > 1 else "prompt.txt"
    prompt = open(p, encoding="utf-8").read()
    res = solve_hill_prompt(prompt)
    for r in res:
        print("SUCCESS n=%d offset=%d block=%d" % (r["n"], r["offset"], r["block"]))
        print(r["text"])
        break
    if not res:
        print("NO_HIT")
