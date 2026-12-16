import sys
import unittest

sys.path.append("/code/hoja_dog_integrated/bot/src")

from myHuggin import HugginManager
from linet import (
    _review_needs_tanchigou_rewrite,
    _review_overlaps_recommendations_too_much,
    _review_lacks_concrete_food_detail,
)


class ReviewTonePromptTest(unittest.TestCase):
    def test_review_prompt_contains_tanchigou_tone_rules(self):
        manager = HugginManager.__new__(HugginManager)
        prompt = manager._build_restaurant_summary_prompt("原始貼文內容")
        self.assertIn("使用繁體中文", prompt)
        self.assertIn("不要使用「汪」", prompt)
        self.assertIn("優先講優惠活動", prompt)
        self.assertIn("明確描述口味", prompt)
        self.assertIn("點出具體品項", prompt)
        self.assertIn("不要寫成空泛稱讚", prompt)


class ReviewToneGuardrailTest(unittest.TestCase):
    def test_rewrite_needed_for_wang_phrase(self):
        self.assertTrue(_review_needs_tanchigou_rewrite("汪，這家很好吃值得一試"))

    def test_rewrite_needed_for_english_review(self):
        self.assertTrue(_review_needs_tanchigou_rewrite("This restaurant is definitely worth a try."))

    def test_rewrite_needed_for_generic_review(self):
        self.assertTrue(_review_needs_tanchigou_rewrite("這家餐廳整體表現很不錯，值得一試。"))

    def test_rewrite_not_needed_for_specific_review(self):
        self.assertFalse(
            _review_needs_tanchigou_rewrite(
                "這家主打濃郁雞湯鍋，湯底有膠質感，雞肉盛和和五品海鮮都很有記憶點。"
            )
        )

    def test_rewrite_needed_for_too_abstract_lifestyle_review(self):
        self.assertTrue(
            _review_needs_tanchigou_rewrite(
                "空間充滿咖啡機運轉與切菜的日常律動感，在高樓層享受悠閒時光，展現生活美學與品質。"
            )
        )


class ReviewRecommendationBoundaryTest(unittest.TestCase):
    def test_review_is_too_list_like_when_it_is_just_dishes(self):
        review = "推薦餐點有雞肉盛和、五品海鮮、烏骨雞、雞佛、蛤蜊、透抽、魚片。"
        dishes = "雞肉盛和、五品海鮮、烏骨雞、雞佛、蛤蜊、透抽、魚片"
        self.assertTrue(_review_overlaps_recommendations_too_much(review, dishes))

    def test_review_can_reference_some_dishes_without_becoming_a_list(self):
        review = "這家湯底偏濃，雞肉盛和和五品海鮮都很有記憶點，適合想吃豐富鍋物的人。"
        dishes = "雞肉盛和、五品海鮮"
        self.assertFalse(_review_overlaps_recommendations_too_much(review, dishes))

    def test_review_with_lifestyle_language_and_only_generic_dishes_needs_rewrite(self):
        review = (
            "貓下去旗下的早午餐品牌，空間充滿咖啡機運轉與切菜的日常律動感。"
            "推薦點份早午餐拼盤搭配現磨咖啡，在高樓層享受悠閒時光。"
            "餐點風味細緻且具層次，是城市中極具生活美學與品質的早餐首選。"
        )
        dishes = "早午餐、咖啡"
        self.assertTrue(_review_lacks_concrete_food_detail(review, dishes))


if __name__ == "__main__":
    unittest.main()
