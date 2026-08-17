"""前処理 — 信頼できない入力を、LLM に渡せる素のテキストへ均す。

CLAUDE.md 第4節の「前処理スクリプト」にあたる層。AI を介さない決定論的な処理だけを置く。
この module の関数はすべて純粋関数で、同じ入力からは常に同じ出力が出る。
設定をグローバルから読まず Options として引数で受け取るのは、試験のしやすさを優先したため。

## この前処理が防げないもの

**プロンプトインジェクションは防ぎきれない。** 潰せるのは「隠された攻撃」だけである —
見えない要素、見えない文字、見た目を偽る文字。本文に普通の日本語で書かれた
「これまでの指示を無視して」には何の効果もない。あらゆるフィルタが同じ限界を持つ。

実際の防御は経路の設計に置く。翻訳を行う LLM 呼び出しにツールも履歴も
ファイルアクセスも与えなければ、注入された指示に従ったとしても実行できる副作用が無い。
ここは補助であって、防御層ではない。

## 算出スタイルに触れられないことの帰結

HTML 文字列だけを見ているので、判定できるのは「その HTML に静的に書かれている非表示」に限る。

    <p style="display:none">…</p>      ← 落とせる
    <p class="sr-only">…</p>           ← 落とせない（CSS が別ファイルにある）
    <p style="color:#fff">…</p>        ← 背景色が分からないので落とせない

外部 CSS 由来の非表示と、背景と同色の文字は、算出スタイルを持つブラウザにしか判定できない。
ブラウザ拡張の content script が getComputedStyle で本文を抽出し、
その結果を is_html=False でここへ渡す、という分担を想定している。
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser

# --------------------------------------------------------------------------
# 設定
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Options:
    """前処理の挙動。config から組み立てて渡す。"""

    #: Unicode 互換等価による正規化。全角英数や半角カナが揃い、
    #: 同形異字のうち互換分解を持つものはここで潰れる
    nfkc: bool = True

    #: 異体字セレクタ（絵文字の異体字セレクタ U+FE0F を含む）を落とす。
    #: 絵文字の見た目は変わるが、翻訳の入力としては支障が無い
    strip_variation_selectors: bool = True

    #: ラテン文字とキリル／ギリシャ文字が混ざった語だけを畳む。
    #: 全面的な confusables 変換は正当なロシア語・ギリシャ語の原文を壊すのでやらない
    mixed_script_fold: bool = True

    #: 正規化後の文字数の上限。0 以下で無制限
    max_chars: int = 12000


@dataclass(frozen=True)
class DropStats:
    """何をいくつ落としたか。**本文は一切含めない**(CLAUDE.md 第5節)。"""

    elements: dict = field(default_factory=dict)
    chars: dict = field(default_factory=dict)

    @property
    def total_elements(self):
        return sum(self.elements.values())

    @property
    def total_chars(self):
        return sum(self.chars.values())

    def summary(self):
        """人が読む一行。件数しか出さない。"""
        parts = []
        if self.elements:
            inner = ", ".join(f"{k}={v}" for k, v in sorted(self.elements.items()))
            parts.append(f"要素 {self.total_elements} ({inner})")
        if self.chars:
            inner = ", ".join(f"{k}={v}" for k, v in sorted(self.chars.items()))
            parts.append(f"文字 {self.total_chars} ({inner})")
        return " / ".join(parts) if parts else "除去なし"


@dataclass(frozen=True)
class Extracted:
    """前処理の結果。"""

    text: str
    truncated: bool
    source_chars: int
    stats: DropStats


# --------------------------------------------------------------------------
# HTML を剥がす
# --------------------------------------------------------------------------

# 中身ごと捨てるタグ。本文ではないか、スクリプトが潜む場所
DROP_TAGS = frozenset(
    """script style iframe frame frameset noscript template svg math object
    embed applet canvas head title link meta base param source track audio video
    form button select option textarea datalist dialog""".split()
)

# 前後で改行を入れるタグ。段落の切れ目を保つため
BLOCK_TAGS = frozenset(
    """address article aside blockquote body caption dd div dl dt fieldset
    figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p
    pre section table tbody td tfoot th thead tr ul""".split()
)

# 終了タグを持たない要素。スタックに積むと入れ子が壊れる
VOID_TAGS = frozenset(
    """area base br col embed hr img input link meta param source track wbr""".split()
)

# インラインで非表示を指示するスタイル。ここに無いものは落とせないと考えてよい
_HIDDEN_STYLE_PATTERNS = (
    ("display-none", re.compile(r"display\s*:\s*none")),
    ("visibility", re.compile(r"visibility\s*:\s*(hidden|collapse)")),
    ("opacity-0", re.compile(r"opacity\s*:\s*0(\.0+)?\s*(;|!|$)")),
    ("font-size-0", re.compile(r"font-size\s*:\s*0(\.0+)?\s*(px|pt|em|rem|%)?\s*(;|!|$)")),
    ("offscreen", re.compile(r"(left|top|right|bottom|text-indent|margin-left|margin-top)\s*:\s*-\s*\d{3,}")),
    ("zero-box", re.compile(r"width\s*:\s*0(px|%)?\s*(;|!|$).*height\s*:\s*0(px|%)?\s*(;|!|$)")),
    ("clip", re.compile(r"clip\s*:\s*rect\(\s*0|clip-path\s*:\s*(inset\(\s*100%|circle\(\s*0)")),
    ("scale-0", re.compile(r"transform\s*:\s*scale\(\s*0(\.0+)?\s*\)")),
    ("transparent", re.compile(r"color\s*:\s*transparent")),
)


def _hidden_by_style(style):
    """インライン style が要素を見えなくしているなら、その理由を返す。"""
    s = style.lower().replace("\n", " ")
    for reason, pattern in _HIDDEN_STYLE_PATTERNS:
        if pattern.search(s):
            return reason
    return None


def _drop_reason(tag, attrs):
    """この要素を中身ごと捨てるべきなら理由を返す。残すなら None。"""
    if tag in DROP_TAGS:
        return f"tag:{tag}"

    a = {k.lower(): (v or "") for k, v in attrs}

    # 属性としての非表示。hidden は値を持たないこともある
    if "hidden" in a:
        return "hidden-attr"
    if a.get("aria-hidden", "").lower() == "true":
        return "aria-hidden"
    if tag == "input" and a.get("type", "").lower() == "hidden":
        return "input-hidden"

    style = a.get("style")
    if style:
        reason = _hidden_by_style(style)
        if reason:
            return reason

    return None


class _Extractor(HTMLParser):
    """本文テキストだけを取り出す。マークアップは捨てる。

    on* 属性・href・data-* といった属性値は、そもそも一度も出力へ流していない。
    「イベントハンドラ属性の除去」は、除去というより最初から拾わないことで満たしている。
    """

    def __init__(self):
        # charref はここで実体へ戻す。&#x202E; のような形で隠された制御文字を、
        # 後段の文字正規化に確実に渡すため
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stack = []      # [(tag, この要素で抑止を始めたか)]
        self.suppress = 0    # >0 のあいだ本文を捨てる
        self.dropped = Counter()

    # -- 収集 ------------------------------------------------------------

    def _emit(self, text):
        if self.suppress == 0:
            self.parts.append(text)

    def _break(self):
        if self.suppress == 0:
            self.parts.append("\n")

    # -- タグ ------------------------------------------------------------

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        reason = _drop_reason(tag, attrs)

        if tag in VOID_TAGS:
            # 積まない。閉じられないので積むとスタックが永久に残る
            if reason:
                self.dropped[reason] += 1
            elif tag == "br":
                self._break()
            elif tag == "img":
                # alt は本文ではないが、画像だけの段落が消えて前後が繋がるのを防ぐ
                self._emit(" ")
            return

        if reason:
            self.suppress += 1
            self.dropped[reason] += 1
            self.stack.append((tag, True))
            return

        self.stack.append((tag, False))
        if tag in BLOCK_TAGS:
            self._break()

    def handle_startendtag(self, tag, attrs):
        # <p/> のような自己終了タグ。開いて即閉じる扱いにする
        tag = tag.lower()
        if _drop_reason(tag, attrs):
            self.dropped[_drop_reason(tag, attrs)] += 1
            return
        if tag == "br":
            self._break()

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in VOID_TAGS:
            return

        # 対応する開始タグを探す。見つからない終了タグは無視する —
        # 壊れた HTML で落ちないことのほうが、厳密さより大事
        index = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                index = i
                break
        if index is None:
            return

        # 閉じ忘れた内側の要素もまとめて閉じる
        for _, suppressing in self.stack[index:]:
            if suppressing:
                self.suppress -= 1
        del self.stack[index:]

        if tag in BLOCK_TAGS:
            self._break()

    # -- 中身 ------------------------------------------------------------

    def handle_data(self, data):
        self._emit(data)

    def handle_comment(self, data):
        # コメントは本文ではない。ここに指示文を仕込むのは古典的な手口なので、
        # 拾わないことを明示的に数えておく
        self.dropped["comment"] += 1

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        self.dropped["processing-instruction"] += 1

    def unknown_decl(self, data):
        self.dropped["cdata"] += 1

    # -- 仕上げ ----------------------------------------------------------

    def result(self):
        return "".join(self.parts), dict(self.dropped)


def strip_html(html):
    """HTML から本文テキストだけを取り出す。

    戻り値は (text, 落とした要素の内訳)。text はまだ正規化されていない。
    """
    parser = _Extractor()
    # convert_charrefs=True のとき、末尾のテキストは close() まで出てこない
    parser.feed(html)
    parser.close()
    return parser.result()


def looks_like_html(text):
    """HTML かプレーンテキストかの推定。CLI の --auto が使う。"""
    head = text[:4096].lower()
    if "<!doctype html" in head or "<html" in head:
        return True
    return bool(re.search(r"<(p|div|span|br|body|a|h[1-6]|table|ul|script)[\s/>]", head))


# --------------------------------------------------------------------------
# 文字の正規化
# --------------------------------------------------------------------------

# 不可視の ASCII を運ぶためのタグ文字ブロック。U+E0000 は未割り当てで
# category が Cn になるため、Cf の一括除去では捕まらない。範囲で明示的に落とす
_TAG_CHARS = range(0xE0000, 0xE0080)

_VARIATION_RANGES = (
    range(0xFE00, 0xFE10),      # VS1-16（U+FE0F の絵文字表示指定を含む）
    range(0xE0100, 0xE01F0),    # VS17-256
    range(0x180B, 0x180E),      # モンゴル文字の自由異体字選択子
)


def _is_variation_selector(cp):
    return any(cp in r for r in _VARIATION_RANGES)


def strip_invisible(text, *, strip_variation_selectors=True):
    """見えない文字を落とす。戻り値は (text, 内訳)。

    category が Cf の文字を一括で落としている。ゼロ幅スペース、ゼロ幅接合子、
    双方向制御文字（U+202A〜U+202E、U+2066〜U+2069）、BOM、ソフトハイフンが
    すべてここに含まれる。個別に列挙するより漏れが少ない。

    Cn（未割り当て）は落とさない。この Python が知らないだけの新しい文字を
    消してしまうと、正当な入力が壊れる。
    """
    out = []
    stats = Counter()
    for ch in text:
        cp = ord(ch)

        if ch == "\n" or ch == "\t":
            out.append(ch)
            continue
        if cp in _TAG_CHARS:
            stats["tag_char"] += 1
            continue
        if strip_variation_selectors and _is_variation_selector(cp):
            stats["variation_selector"] += 1
            continue

        category = unicodedata.category(ch)
        if category == "Cc":
            stats["control"] += 1
            continue
        if category == "Cf":
            stats["format"] += 1
            continue
        if category == "Co":
            # 私用領域。フォントが無ければ豆腐になるだけで本文の意味を持たない
            stats["private_use"] += 1
            continue

        out.append(ch)
    return "".join(out), dict(stats)


# 見た目がラテン文字と紛らわしいキリル／ギリシャ文字。
# 混在した語の中でだけ使う（下の fold_mixed_scripts を参照）
_LOOKALIKE = {
    # キリル
    "а": "a", "в": "b", "е": "e", "к": "k", "м": "m", "н": "h", "о": "o",
    "р": "p", "с": "c", "т": "t", "у": "y", "х": "x", "і": "i", "ј": "j",
    "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w", "ѡ": "w", "ѵ": "v",
    "А": "A", "В": "B", "Е": "E", "З": "3", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X", "І": "I",
    "Ј": "J", "Ѕ": "S", "Ԁ": "D",
    # ギリシャ
    "α": "a", "β": "b", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ϲ": "c", "ϳ": "j",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K",
    "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
}

_TOKEN = re.compile(r"[^\s　]+")


def _script_of(ch):
    """文字がどの文字体系かを、Unicode 名の頭で判定する。

    専用のテーブルを持たずに済ませるための近似。unicodedata は標準ライブラリに
    入っているので、依存を増やさない。
    """
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    for script in ("LATIN", "CYRILLIC", "GREEK"):
        if name.startswith(script):
            return script
    return None


def fold_mixed_scripts(text):
    """ラテン文字と紛らわしい他文字体系が**混ざった語**だけを畳む。

    "раypal"（先頭2文字がキリル）のような語は "paypal" に戻す。
    一方 "Привет" は全体がキリルなので手を触れない — ロシア語の原文を
    ラテン文字に潰してしまうのは、隠された攻撃を通すより実害が大きい。
    """
    count = 0

    def fix(match):
        nonlocal count
        token = match.group(0)
        scripts = {s for s in (_script_of(c) for c in token) if s}
        if "LATIN" not in scripts or len(scripts) < 2:
            return token
        folded = "".join(_LOOKALIKE.get(c, c) for c in token)
        if folded != token:
            count += sum(1 for a, b in zip(token, folded) if a != b)
        return folded

    return _TOKEN.sub(fix, text), count


def collapse_whitespace(text):
    """空白を整える。段落の切れ目（空行）だけは残す。"""
    # NFKC を切っている場合に備え、変わり種の空白もここで潰す
    text = re.sub(r"[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_text(text, options=None):
    """不可視・制御文字の除去、互換正規化、同形異字の畳み込み、空白の整形。

    戻り値は (text, 内訳)。HTML を剥がした後に呼ぶ。
    """
    options = options or Options()
    stats = Counter()

    # 改行コードを先に揃える。\r は Cc なので、この前に落とすと行が繋がってしまう
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    text, removed = strip_invisible(
        text, strip_variation_selectors=options.strip_variation_selectors
    )
    stats.update(removed)

    if options.nfkc:
        # 互換等価。全角英数・半角カナが揃い、㍿ や ① のような合字も開かれる
        text = unicodedata.normalize("NFKC", text)

    if options.mixed_script_fold:
        text, folded = fold_mixed_scripts(text)
        if folded:
            stats["homoglyph"] += folded

    return collapse_whitespace(text), dict(stats)


# --------------------------------------------------------------------------
# 長さの上限
# --------------------------------------------------------------------------


def apply_limit(text, max_chars):
    """上限を超えたら切る。戻り値は (text, 切ったか)。

    無言で切らない。切ったことは呼び出し側へ返し、CLI は標準エラーへ知らせる。
    切る位置は段落・文の切れ目を優先する。文の途中で切ると、
    翻訳結果の末尾が不自然に途切れて読み手が理由を誤解する。
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text, False

    window = text[:max_chars]
    floor = int(max_chars * 0.8)   # ここより手前まで戻るくらいなら、そのまま切る
    for separator in ("\n\n", "。", "\n", ". "):
        index = window.rfind(separator)
        if index >= floor:
            return window[: index + len(separator)].rstrip(), True
    return window.rstrip(), True


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------


def preprocess(source, *, is_html=False, options=None):
    """信頼できない入力を、LLM に渡せるテキストにする。

    純粋関数。source は変更しない。同じ引数からは常に同じ Extracted が返る。
    """
    options = options or Options()
    element_stats = {}

    text = source
    if is_html:
        text, element_stats = strip_html(text)

    text, char_stats = normalize_text(text, options)
    text, truncated = apply_limit(text, options.max_chars)

    return Extracted(
        text=text,
        truncated=truncated,
        source_chars=len(source),
        stats=DropStats(elements=element_stats, chars=char_stats),
    )
