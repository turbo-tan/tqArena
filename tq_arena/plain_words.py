"""Tells a request in plain words ("show the top 50 stocks") from Python, also from Python with a typing mistake.

Used before a notebook cell runs (notebook.py). It only parses and looks at words, no model is asked. When it is not sure,
the text counts as Python: the usual error is better than calling somebody's code a request.
"""
import ast
import re
import unicodedata

# Words that Python lines start with. Such a line needs a word of SENTENCE that is no name in the line.
STARTS = set("import from for while if with return print class del global try else break continue pass match case".split())
ALWAYS_CODE = set("def lambda elif except finally nonlocal async await yield raise assert".split())
KEYWORDS = STARTS - {"print", "match", "case"} | ALWAYS_CODE | {"and", "or", "not", "in", "is", "as", "none", "true", "false"}
# Words that hold a sentence together and are seldom names in code. Builtins such as all, any and sum are not here.
SENTENCE = set("""the an of to me my by each every this that these those it its their them than per into between over using please
what which how who why where when does should want need only also then on at largest biggest highest lowest""".split())
VERBS = set("""show plot draw make create list compute calculate find explain sort compare count group filter load read write save
give get tell display add remove build summarise summarize describe use zeige zeichne muestra dibuja crea montre affiche dessine
mostra disegna toon maak""".split())
SHELL = set("pip conda mamba cd ls ll pwd mkdir timeit matplotlib".split())  # IPython runs these lines without a %
NAME = r"[^\W\d]\w*"
TARGET = rf"{NAME}(?:\.\w+|\[[^\]]*\])*"
ASSIGNMENT = re.compile(rf"{TARGET}(?:\s*,\s*{TARGET})*\s*(?::[^=]*)?(?:[-+*/%&|^@]|//|\*\*)?=")
QUOTED = re.compile(r"(?<!\w)([\"'])(?:(?!\1).)*\1(?!\w)")
COMMENT = re.compile(r"(?:^|\s)#(?!\d).*")
MARKS = re.compile(r"\w\((?!s\))|[\[\]{}\\|]|[^\W\d]\"\S")
OPERATOR = re.compile(r"\s(?:[-+*/%]|[=<>!]=|[<>]|[-+*/]?=)\s")
NAMES = re.compile(rf"{NAME}\s+{NAME}(?:\s*,\s*{NAME})+$|.*\w_|.*_\w|.*\bimport\b|[^(]*\)")  # "retun total, units"
IMPORT = re.compile(rf"from\s+[\w.]+\s+import\b|({NAME})\s+[\w.]+\s+as?\s+\w{{1,4}}$")
NO_SPACES = re.compile(r"[\u0e00-\u0eff\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")  # Thai, Lao, Khmer, Japanese, Chinese
TRIM = ".,;:!?\"'()\u00ab\u00bb\u00bf\u00a1\u2018\u2019\u201c\u201d\u201e\u2026\u3001\u3002\uff0c\uff1a\uff01\uff1f%$\u20ac\u061f\u060c\u0964"


def word(token):
    """The word without punctuation in lower case, or None for a name of one letter, a number or a piece of code."""
    token = token.strip(TRIM)
    letters = [c for c in token if unicodedata.category(c)[0] in "LM"]
    if len(letters) < 2 or any(c not in letters and c not in "&'\u2019-/_" for c in token):
        return None
    return token.lower()


def line_kind(line):
    """"code", "words", or None when the line alone does not say."""
    if '"""' in line or "'''" in line:
        return "code"
    line = COMMENT.sub("", QUOTED.sub(" ", line)).strip()
    if not line:
        return None
    if re.match(r"[%!?]\S", line) or ASSIGNMENT.match(line):
        return "code"
    line = re.sub(r"^(?:[-*\u2022]|\d+[.)])\s+", "", line)
    tokens = line.split()
    article = any(a.lower() == "a" and word(b) and b not in KEYWORDS for a, b in zip(tokens, tokens[1:]))
    words = [word(token) for token in tokens if token.lower() != "a"] or [None]
    first = tokens[0].rstrip(":,")
    if first in ALWAYS_CODE or re.match(rf"{NAME}[.(\[]\S", first) or re.match(rf"{NAME}\(", line):
        return "code"
    imports = IMPORT.match(line)  # also with a mistake in the first word: "imort numpy as np"
    if imports and (imports[1] or "").lower() not in VERBS:
        return "code"
    names = set(re.findall(rf"^for\s+({NAME})\s+in\b", line))
    signals = {w for w in words if w in SENTENCE} - names | ({"a"} if article else set())
    plain = [w for w in words if w and w not in KEYWORDS and w != "print"]
    sure = len(signals) + (words[0] in VERBS)
    if MARKS.search(line) and sure < 2 or not sure and (NAMES.match(line) or OPERATOR.search(line) and len(plain) < 4):
        return "code"
    if first in STARTS:
        return "words" if signals and len(plain) > 1 else "code"
    if len(NO_SPACES.findall(line)) >= 5:
        return "words"
    question = line[-1] in "?\uff1f\u061f"
    beside = any(a in plain and b in plain for a, b in zip(words, words[1:]))  # two words side by side are never Python
    enough = len(plain) >= (2 if sure else 3)
    return "words" if enough and (beside or question) else None


def parses(source):
    """Python or IPython (%timeit, !ls, df?) that can run."""
    try:
        ast.parse(source)
        return True
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        pass
    from IPython.core.inputtransformer2 import TransformerManager
    try:
        ast.parse(TransformerManager().transform_cell(source))
        return True
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


def is_request(source, known=()):
    """True when a code cell holds a request in plain words. known: names of the variables that exist now."""
    text = source.strip()
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) == 1 and text.split()[0] in SHELL:
        return False
    kinds = set()
    for line in lines:
        kinds.add(line_kind(line))
        if "code" in kinds:
            return False
    if "words" not in kinds:
        return False
    if text.isidentifier():  # a sentence without spaces is also a valid name
        return text not in known
    # "What is the price?" is IPython's help for "price", so a question in words is not parsed
    return any(line.rstrip()[-1] in "?\uff1f" and line_kind(line) == "words" for line in lines) or not parses(source)
