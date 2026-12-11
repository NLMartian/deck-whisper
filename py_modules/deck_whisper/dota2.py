import re
from functools import lru_cache
from pathlib import Path


APP_ID = 570


@lru_cache(maxsize=1)
def _corrections():
    aliases = {}
    for line in Path(__file__).with_name("dota2_terms.tsv").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            term, *variants = line.split("\t")
            for variant in variants:
                aliases[variant] = term
    pattern = re.compile("|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True)))
    return aliases, pattern


def correct_terms(text: str) -> str:
    aliases, pattern = _corrections()
    return pattern.sub(lambda match: aliases[match[0]], text)
