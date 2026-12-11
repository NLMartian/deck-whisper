import unittest

from py_modules.deck_whisper.dota2 import correct_terms


class DotaTermsTest(unittest.TestCase):
    def test_corrects_spoken_hero_and_item_shortcuts(self):
        self.assertEqual(
            correct_terms("晓黑出了 up 账，大屁鼓买龙芯，牛投留大，威艾斯救皮诶，先别交 b k b。"),
            "小黑出了 A杖，大屁股买龙心，牛头留大，VS救PA，先别交 BKB。",
        )

    def test_normalizes_acronyms_inside_chinese_text(self):
        self.assertEqual(correct_terms("v s换p.a，给小黑一个a 仗。"), "VS换PA，给小黑一个A杖。")
        self.assertEqual(correct_terms("A杖 小黑 龙心 牛头 大屁股 VS PA"), "A杖 小黑 龙心 牛头 大屁股 VS PA")

    def test_preserves_english_words_and_recognized_hero_names(self):
        text = "pass the save in CSV, v2s, napa, 葬礼、针眼、我怕。阿哈利姆神杖、复仇之魂、幻影刺客。"
        self.assertEqual(correct_terms(text), text)

    def test_prefers_the_full_phrase_when_aliases_overlap(self):
        self.assertEqual(correct_terms("威艾斯换衣下，阿哈里姆神仗好了。"), "VS换一下，阿哈利姆神杖好了。")
