import re
from functools import lru_cache
from pathlib import Path


APP_ID = 570
ASCII_WORD = r"[a-z0-9_]"
LETTER_SEPARATORS = str.maketrans("", "", " .")


def _alias_key(text: str) -> str:
    text = text.lower()
    return text.translate(LETTER_SEPARATORS) if text.isascii() else text


def _alias_pattern(alias: str) -> str:
    if alias.isascii() and alias.isalpha():
        pattern = r"[ .]*".join(alias)
    else:
        pattern = re.escape(alias)
    if re.fullmatch(ASCII_WORD, alias[0]):
        pattern = rf"(?<!{ASCII_WORD}){pattern}"
    if re.fullmatch(ASCII_WORD, alias[-1]):
        pattern += rf"(?!{ASCII_WORD})"
    return pattern


@lru_cache(maxsize=1)
def _corrections():
    aliases = {}
    for line in Path(__file__).with_name("dota2_terms.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            term, *variants = line.split("\t")
            if term[0].isascii() and term[0].isalpha():
                variants.append(term)
            aliases.update((_alias_key(variant), term) for variant in variants)

    pattern = re.compile(
        "|".join(_alias_pattern(alias) for alias in sorted(aliases, key=len, reverse=True)),
        re.IGNORECASE | re.ASCII,
    )
    return aliases, pattern


def correct_terms(text: str) -> str:
    aliases, pattern = _corrections()
    return pattern.sub(lambda match: aliases[_alias_key(match[0])], text)
