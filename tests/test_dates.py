"""The date-phrase parser: one table-driven test per row of the phrase table (docs/dates.md)."""
import datetime
import time
import unittest

from feiyu_memgate.core import dates

# The days the answers are checked on. Weekdays are those of 2026 and 2024.
FRI = "2026-12-04"        # an ordinary Friday
MON = "2026-11-30"        # a Monday
SUN = "2026-12-06"        # a Sunday
FIRST = "2026-03-01"      # the 1st of a month (a Sunday)
LAST = "2026-04-30"       # the last day of a month (a Thursday)
NEW_YEAR = "2026-01-01"   # 1 January (a Thursday)
YEAR_END = "2026-12-31"   # 31 December (a Thursday)
LEAP = "2024-02-29"       # 29 February of a leap year (a Thursday)
SPRING = "2026-04-15"
SUMMER = "2026-07-20"
AUTUMN = "2026-10-10"
WINTER = "2026-01-15"


def day(text):
    return datetime.date.fromisoformat(text)


def found(text, today):
    return dates.find_range(text, day(today))


def rng(text, today):
    """(start, end) as ISO strings, or None when the text holds no phrase."""
    got = found(text, today)
    return None if got is None else (got.start.isoformat(), got.end.isoformat())


class Table(unittest.TestCase):
    def check(self, rows):
        """rows: (phrase, today, start, end); end None means one day. Also the phrase inside a sentence."""
        for phrase, today, start, end in rows:
            expected = (start, start if end is None else end)
            with self.subTest(phrase=phrase, today=today):
                self.assertEqual(rng(phrase, today), expected)
                self.assertEqual(rng("我想问问%s的事情" % phrase if phrase.isascii() is False
                                     else "I want to ask about %s please" % phrase, today), expected)

    def check_none(self, texts, today=FRI):
        for text in texts:
            with self.subTest(text=text):
                self.assertIsNone(found(text, today))


class ChineseDays(Table):
    def test_today(self):
        self.check([("今天", FRI, FRI, None), ("今日", FRI, FRI, None), ("今天", NEW_YEAR, NEW_YEAR, None)])

    def test_yesterday(self):
        rows = []
        for phrase in ("昨天", "昨日", "昨晚", "昨夜"):
            rows += [(phrase, FRI, "2026-12-03", None), (phrase, FIRST, "2026-02-28", None),
                     (phrase, NEW_YEAR, "2025-12-31", None), (phrase, LEAP, "2024-02-28", None)]
        rows.append(("昨天", "2024-03-01", "2024-02-29", None))
        self.check(rows)

    def test_the_day_before_yesterday(self):
        self.check([("前天", FRI, "2026-12-02", None), ("前天", FIRST, "2026-02-27", None),
                    ("大前天", FRI, "2026-12-01", None), ("大前天", NEW_YEAR, "2025-12-29", None)])

    def test_n_days_ago(self):
        rows = []
        for tail in ("天前", "天之前", "天以前"):
            rows += [("3" + tail, FRI, "2026-12-01", None), ("３" + tail, FRI, "2026-12-01", None),
                     ("三" + tail, FRI, "2026-12-01", None), ("两" + tail, FRI, "2026-12-02", None),
                     ("十二" + tail, FRI, "2026-11-22", None), ("二十三" + tail, FRI, "2026-11-11", None),
                     ("十" + tail, FRI, "2026-11-24", None), ("九十九" + tail, FRI, "2026-08-27", None)]
        rows += [("999天前", FRI, "2024-03-10", None), ("1天前", "2024-03-01", "2024-02-29", None),
                 ("30天前", NEW_YEAR, "2025-12-02", None)]
        self.check(rows)

    def test_n_days_ago_needs_one_to_999(self):
        self.check_none(["0天前", "1000天前", "1234天前", "０天前"])

    def test_this_week(self):
        rows = []
        for phrase in ("这周", "本周", "这星期", "这个星期", "这礼拜", "这个礼拜"):
            rows += [(phrase, FRI, MON, FRI), (phrase, MON, MON, MON), (phrase, SUN, MON, SUN),
                     (phrase, NEW_YEAR, "2025-12-29", NEW_YEAR)]
        self.check(rows)

    def test_last_week(self):
        rows = []
        for phrase in ("上周", "上星期", "上个星期", "上礼拜", "上个礼拜"):
            rows += [(phrase, FRI, "2026-11-23", "2026-11-29"), (phrase, MON, "2026-11-23", "2026-11-29"),
                     (phrase, SUN, "2026-11-23", "2026-11-29"), (phrase, NEW_YEAR, "2025-12-22", "2025-12-28")]
        self.check(rows)

    def test_the_week_before_last(self):
        rows = []
        for phrase in ("上上周", "上上星期", "上上个星期", "上上礼拜"):
            rows += [(phrase, FRI, "2026-11-16", "2026-11-22"), (phrase, MON, "2026-11-16", "2026-11-22"),
                     (phrase, SUN, "2026-11-16", "2026-11-22")]
        self.check(rows)

    def test_n_weeks_ago(self):
        rows = []
        for phrase, weeks in (("1周前", 1), ("2周前", 2), ("两周前", 2), ("三周前", 3), ("3个星期前", 3),
                              ("三个礼拜前", 3), ("十周前", 10)):
            monday = day(MON) - datetime.timedelta(weeks=weeks)
            rows.append((phrase, FRI, monday.isoformat(), (monday + datetime.timedelta(days=6)).isoformat()))
        rows.append(("两周前", MON, "2026-11-16", "2026-11-22"))
        rows.append(("两周前", SUN, "2026-11-16", "2026-11-22"))
        self.check(rows)

    def test_a_weekday_of_last_week(self):
        names = {"一": "2026-11-23", "二": "2026-11-24", "三": "2026-11-25", "四": "2026-11-26", "五": "2026-11-27",
                 "六": "2026-11-28", "日": "2026-11-29", "天": "2026-11-29"}
        rows = []
        for prefix in ("上周", "上星期", "上礼拜"):
            for name, iso in names.items():
                rows += [(prefix + name, FRI, iso, None), (prefix + name, SUN, iso, None)]
        self.check(rows)

    def test_a_weekday_of_this_week_also_when_still_to_come(self):
        names = {"一": "2026-11-30", "二": "2026-12-01", "三": "2026-12-02", "四": "2026-12-03", "五": "2026-12-04",
                 "六": "2026-12-05", "日": "2026-12-06", "天": "2026-12-06"}
        rows = []
        for prefix in ("这周", "本周", "周", "星期", "礼拜"):
            for name, iso in names.items():
                rows += [(prefix + name, FRI, iso, None), (prefix + name, MON, iso, None), (prefix + name, SUN, iso, None)]
        self.check(rows)
        self.assertTrue(found("周日", FRI).future)
        self.assertFalse(found("周五", FRI).future)
        self.assertFalse(found("周一", FRI).future)
        self.assertTrue(found("周二", MON).future)

    def test_last_weekend(self):
        rows = []
        for phrase in ("上周末", "上个周末"):
            rows += [(phrase, FRI, "2026-11-28", "2026-11-29"), (phrase, MON, "2026-11-28", "2026-11-29"),
                     (phrase, SUN, "2026-11-28", "2026-11-29"), (phrase, NEW_YEAR, "2025-12-27", "2025-12-28")]
        self.check(rows)

    def test_this_weekend(self):
        rows = []
        for phrase in ("这周末", "这个周末", "周末"):
            rows += [(phrase, FRI, "2026-12-05", "2026-12-06"), (phrase, MON, "2026-12-05", "2026-12-06"),
                     (phrase, SUN, "2026-12-05", "2026-12-06")]
        self.check(rows)
        self.assertTrue(found("周末", FRI).future)
        self.assertFalse(found("周末", SUN).future)


class EnglishDays(Table):
    def test_today_and_yesterday(self):
        self.check([("today", FRI, FRI, None), ("Today", FRI, FRI, None), ("TODAY", NEW_YEAR, NEW_YEAR, None),
                    ("yesterday", FRI, "2026-12-03", None), ("Yesterday", FIRST, "2026-02-28", None),
                    ("last night", FRI, "2026-12-03", None), ("Last Night", NEW_YEAR, "2025-12-31", None),
                    ("the day before yesterday", FRI, "2026-12-02", None),
                    ("The Day Before Yesterday", FIRST, "2026-02-27", None)])

    def test_n_days_ago(self):
        self.check([("3 days ago", FRI, "2026-12-01", None), ("three days ago", FRI, "2026-12-01", None),
                    ("Three Days Ago", FRI, "2026-12-01", None), ("1 day ago", FRI, "2026-12-03", None),
                    ("a day ago", FRI, "2026-12-03", None), ("an day ago", FRI, "2026-12-03", None),
                    ("twelve days ago", FRI, "2026-11-22", None), ("one day ago", FRI, "2026-12-03", None),
                    ("13 days ago", FRI, "2026-11-21", None), ("999 days ago", FRI, "2024-03-10", None),
                    ("30 days ago", NEW_YEAR, "2025-12-02", None)])

    def test_n_days_ago_needs_one_to_999(self):
        self.check_none(["0 days ago", "1000 days ago", "thirteen days ago"])

    def test_this_week_and_last_week(self):
        self.check([("this week", FRI, MON, FRI), ("this week", MON, MON, MON), ("this week", SUN, MON, SUN),
                    ("this week", NEW_YEAR, "2025-12-29", NEW_YEAR),
                    ("last week", FRI, "2026-11-23", "2026-11-29"), ("last week", MON, "2026-11-23", "2026-11-29"),
                    ("last week", SUN, "2026-11-23", "2026-11-29"),
                    ("Last Week", NEW_YEAR, "2025-12-22", "2025-12-28")])

    def test_n_weeks_ago(self):
        self.check([("2 weeks ago", FRI, "2026-11-16", "2026-11-22"), ("a week ago", FRI, "2026-11-23", "2026-11-29"),
                    ("one week ago", SUN, "2026-11-23", "2026-11-29"), ("1 week ago", FRI, "2026-11-23", "2026-11-29"),
                    ("three weeks ago", MON, "2026-11-09", "2026-11-15"),
                    ("12 weeks ago", FRI, "2026-09-07", "2026-09-13")])

    def test_a_weekday_of_last_week(self):
        names = {"monday": "2026-11-23", "tuesday": "2026-11-24", "wednesday": "2026-11-25", "thursday": "2026-11-26",
                 "friday": "2026-11-27", "saturday": "2026-11-28", "sunday": "2026-11-29"}
        rows = []
        for name, iso in names.items():
            rows += [("last " + name, FRI, iso, None), ("Last " + name.title(), SUN, iso, None),
                     ("LAST " + name.upper(), MON, iso, None)]
        self.check(rows)

    def test_a_weekday_of_this_week(self):
        names = {"monday": "2026-11-30", "tuesday": "2026-12-01", "wednesday": "2026-12-02", "thursday": "2026-12-03",
                 "friday": "2026-12-04", "saturday": "2026-12-05", "sunday": "2026-12-06"}
        rows = []
        for name, iso in names.items():
            rows += [("on " + name, FRI, iso, None), ("this " + name, SUN, iso, None),
                     ("On " + name.title(), MON, iso, None)]
        self.check(rows)
        self.assertTrue(found("on Sunday", FRI).future)
        self.assertFalse(found("on Friday", FRI).future)

    def test_weekends(self):
        self.check([("last weekend", FRI, "2026-11-28", "2026-11-29"), ("last weekend", SUN, "2026-11-28", "2026-11-29"),
                    ("this weekend", FRI, "2026-12-05", "2026-12-06"), ("this weekend", SUN, "2026-12-05", "2026-12-06"),
                    ("the weekend", MON, "2026-12-05", "2026-12-06"), ("The Weekend", FRI, "2026-12-05", "2026-12-06"),
                    ("last weekend", NEW_YEAR, "2025-12-27", "2025-12-28")])

    def test_words_that_only_contain_a_phrase_are_none(self):
        self.check_none(["mondays", "on Mondays", "last Mondays", "yesterdays", "todays", "weekdays",
                         "this weekends", "xtoday", "todayx"])


class ChineseMonths(Table):
    def test_this_month(self):
        rows = []
        for phrase in ("这个月", "本月"):
            rows += [(phrase, FRI, "2026-12-01", FRI), (phrase, FIRST, FIRST, FIRST), (phrase, LAST, "2026-04-01", LAST),
                     (phrase, NEW_YEAR, NEW_YEAR, NEW_YEAR), (phrase, LEAP, "2024-02-01", LEAP)]
        self.check(rows)

    def test_last_month(self):
        rows = []
        for phrase in ("上个月", "上月"):
            rows += [(phrase, FRI, "2026-11-01", "2026-11-30"), (phrase, FIRST, "2026-02-01", "2026-02-28"),
                     (phrase, NEW_YEAR, "2025-12-01", "2025-12-31"), (phrase, LEAP, "2024-01-01", "2024-01-31"),
                     (phrase, "2024-03-15", "2024-02-01", "2024-02-29"), (phrase, YEAR_END, "2026-11-01", "2026-11-30")]
        self.check(rows)

    def test_the_month_before_last(self):
        self.check([("上上个月", FRI, "2026-10-01", "2026-10-31"), ("上上个月", NEW_YEAR, "2025-11-01", "2025-11-30"),
                    ("上上个月", FIRST, "2026-01-01", "2026-01-31"), ("上上个月", "2024-04-10", "2024-02-01", "2024-02-29")])

    def test_n_months_ago(self):
        self.check([("1个月前", FRI, "2026-11-01", "2026-11-30"), ("3个月前", FRI, "2026-09-01", "2026-09-30"),
                    ("两个月前", FRI, "2026-10-01", "2026-10-31"), ("三个月前", NEW_YEAR, "2025-10-01", "2025-10-31"),
                    ("12个月前", FRI, "2025-12-01", "2025-12-31"), ("二十个月前", FRI, "2025-04-01", "2025-04-30"),
                    ("十二个月前", YEAR_END, "2025-12-01", "2025-12-31")])

    def test_parts_of_a_month_alone_mean_this_month(self):
        self.check([("月初", FRI, "2026-12-01", "2026-12-10"), ("月中", FRI, "2026-12-11", "2026-12-20"),
                    ("月底", FRI, "2026-12-21", "2026-12-31"), ("月末", FRI, "2026-12-21", "2026-12-31"),
                    ("月底", LAST, "2026-04-21", LAST), ("月底", LEAP, "2024-02-21", LEAP),
                    ("月底", "2026-02-10", "2026-02-21", "2026-02-28"), ("月初", NEW_YEAR, NEW_YEAR, "2026-01-10")])
        self.assertTrue(found("月底", FRI).future)
        self.assertFalse(found("月初", FRI).future)

    def test_parts_of_a_month_after_a_month_phrase(self):
        self.check([("这个月初", FRI, "2026-12-01", "2026-12-10"), ("本月中", FRI, "2026-12-11", "2026-12-20"),
                    ("本月底", FRI, "2026-12-21", "2026-12-31"), ("这个月末", FRI, "2026-12-21", "2026-12-31"),
                    ("上个月底", FRI, "2026-11-21", "2026-11-30"), ("上月初", FRI, "2026-11-01", "2026-11-10"),
                    ("上个月中", FRI, "2026-11-11", "2026-11-20"), ("上上个月底", FRI, "2026-10-21", "2026-10-31"),
                    ("上个月末", NEW_YEAR, "2025-12-21", "2025-12-31"), ("上个月底", FIRST, "2026-02-21", "2026-02-28"),
                    ("上个月底", "2024-03-15", "2024-02-21", "2024-02-29"), ("下个月初", FRI, "2027-01-01", "2027-01-10"),
                    ("下月底", FRI, "2027-01-21", "2027-01-31"), ("3个月前月初", FRI, "2026-09-01", "2026-09-10")])

    def test_a_named_month_is_the_most_recent_that_has_begun(self):
        rows = [(phrase, FRI, "2026-03-01", "2026-03-31") for phrase in ("三月", "3月", "３月", "三月份", "3月份")]
        rows += [("12月", FRI, "2026-12-01", "2026-12-31"), ("十二月", FRI, "2026-12-01", "2026-12-31"),
                 ("12月份", FRI, "2026-12-01", "2026-12-31"), ("十二月份", NEW_YEAR, "2025-12-01", "2025-12-31"),
                 ("十月", FRI, "2026-10-01", "2026-10-31"), ("10月", NEW_YEAR, "2025-10-01", "2025-10-31"),
                 ("二月", LEAP, "2024-02-01", "2024-02-29"), ("2月", FIRST, "2026-02-01", "2026-02-28"),
                 ("3月", FIRST, "2026-03-01", "2026-03-31"), ("4月", FIRST, "2025-04-01", "2025-04-30"),
                 ("一月", NEW_YEAR, "2026-01-01", "2026-01-31"), ("1月", YEAR_END, "2026-01-01", "2026-01-31"),
                 ("2月", "2025-05-01", "2025-02-01", "2025-02-28"), ("3月", "2024-04-01", "2024-03-01", "2024-03-31")]
        self.check(rows)

    def test_a_named_day_is_the_most_recent_that_is_not_after_today(self):
        self.check([("3月5日", FRI, "2026-03-05", None), ("3月5号", FRI, "2026-03-05", None),
                    ("三月五日", FRI, "2026-03-05", None), ("３月５日", FRI, "2026-03-05", None),
                    ("12月4日", FRI, FRI, None), ("12月5日", FRI, "2025-12-05", None),
                    ("3月1日", FIRST, FIRST, None), ("3月2日", FIRST, "2025-03-02", None),
                    ("2月29日", FRI, "2024-02-29", None), ("二月二十九号", FRI, "2024-02-29", None),
                    ("2月29日", LEAP, LEAP, None), ("2月29日", "2025-03-01", "2024-02-29", None),
                    ("十二月二十五日", FRI, "2025-12-25", None), ("1月1日", FRI, NEW_YEAR, None),
                    ("十二月三十一日", FRI, "2025-12-31", None), ("4月30日", LAST, LAST, None),
                    ("12月31日", YEAR_END, YEAR_END, None)])

    def test_days_and_months_that_do_not_exist_are_not_phrases(self):
        self.check_none(["2月30日", "4月31日", "6月31号", "2025年2月29日", "13月", "0月", "13月5日", "2月0日", "113月",
                         "2025年13月", "2025年2月30日", "我是2月30日出生的", "2月32日"])


class ChineseYears(Table):
    def test_this_year(self):
        self.check([("今年", FRI, "2026-01-01", FRI), ("今年", NEW_YEAR, NEW_YEAR, NEW_YEAR),
                    ("今年", YEAR_END, "2026-01-01", YEAR_END), ("今年", LEAP, "2024-01-01", LEAP)])

    def test_last_year_and_the_year_before(self):
        self.check([("去年", FRI, "2025-01-01", "2025-12-31"), ("去年", NEW_YEAR, "2025-01-01", "2025-12-31"),
                    ("去年", LEAP, "2023-01-01", "2023-12-31"), ("去年", "2025-06-01", "2024-01-01", "2024-12-31"),
                    ("前年", FRI, "2024-01-01", "2024-12-31"), ("前年", "2026-05-05", "2024-01-01", "2024-12-31"),
                    ("前年", YEAR_END, "2024-01-01", "2024-12-31")])

    def test_n_years_ago(self):
        self.check([("1年前", FRI, "2025-01-01", "2025-12-31"), ("3年前", FRI, "2023-01-01", "2023-12-31"),
                    ("两年前", FRI, "2024-01-01", "2024-12-31"), ("十年前", FRI, "2016-01-01", "2016-12-31"),
                    ("三年前", NEW_YEAR, "2023-01-01", "2023-12-31")])

    def test_a_month_of_this_last_or_the_year_before_last(self):
        self.check([("去年3月", FRI, "2025-03-01", "2025-03-31"), ("去年三月", FRI, "2025-03-01", "2025-03-31"),
                    ("去年12月", NEW_YEAR, "2025-12-01", "2025-12-31"), ("前年12月", FRI, "2024-12-01", "2024-12-31"),
                    ("前年2月", FRI, "2024-02-01", "2024-02-29"), ("去年二月", LEAP, "2023-02-01", "2023-02-28"),
                    ("今年3月", FRI, "2026-03-01", "2026-03-31"), ("今年十二月", FRI, "2026-12-01", "2026-12-31"),
                    ("今年12月", FIRST, "2026-12-01", "2026-12-31"), ("今年3月份", FRI, "2026-03-01", "2026-03-31")])
        self.assertTrue(found("今年12月", FIRST).future)
        self.assertFalse(found("今年12月", FRI).future)

    def test_an_explicit_year_month_or_day(self):
        self.check([("2025年", FRI, "2025-01-01", "2025-12-31"), ("２０２５年", FRI, "2025-01-01", "2025-12-31"),
                    ("2025年3月", FRI, "2025-03-01", "2025-03-31"), ("2025年三月", FRI, "2025-03-01", "2025-03-31"),
                    ("2025年3月份", FRI, "2025-03-01", "2025-03-31"), ("2025年2月", FRI, "2025-02-01", "2025-02-28"),
                    ("2024年2月", FRI, "2024-02-01", "2024-02-29"), ("2025年3月14日", FRI, "2025-03-14", None),
                    ("2025年三月十四号", FRI, "2025-03-14", None), ("2024年2月29日", FRI, "2024-02-29", None),
                    ("2025-03-14", FRI, "2025-03-14", None), ("2024-02-29", FRI, "2024-02-29", None),
                    ("1900年", FRI, "1900-01-01", "1900-12-31"), ("2199年", FRI, "2199-01-01", "2199-12-31"),
                    ("1900-01-01", FRI, "1900-01-01", None), ("2199-12-31", FRI, "2199-12-31", None),
                    ("2027年", FRI, "2027-01-01", "2027-12-31")])
        self.assertTrue(found("2027年", FRI).future)
        self.assertTrue(found("2027-01-02", FRI).future)
        self.assertFalse(found("2026年", FRI).future)
        self.assertFalse(found("2025-03-14", FRI).future)

    def test_years_outside_1900_to_2199_are_not_phrases(self):
        self.check_none(["1899年", "2200年", "1899-12-31", "2200-01-01", "2025-13-01", "2025-02-29", "2025-00-10",
                         "2025-03-32", "0000年"])

    def test_a_year_inside_a_longer_run_of_digits_is_not_a_year(self):
        self.check_none(["12025年", "20250年", "12025-03-14", "2025-03-145"])


class ChineseSeasons(Table):
    def test_a_season_alone_is_the_most_recent_that_has_begun(self):
        rows = []
        for suffix in ("天", "季"):
            rows += [("春" + suffix, SPRING, "2026-03-01", SPRING), ("夏" + suffix, SPRING, "2025-06-01", "2025-08-31"),
                     ("秋" + suffix, SPRING, "2025-09-01", "2025-11-30"), ("冬" + suffix, SPRING, "2025-12-01", "2026-02-28"),
                     ("春" + suffix, SUMMER, "2026-03-01", "2026-05-31"), ("夏" + suffix, SUMMER, "2026-06-01", SUMMER),
                     ("秋" + suffix, SUMMER, "2025-09-01", "2025-11-30"), ("冬" + suffix, SUMMER, "2025-12-01", "2026-02-28"),
                     ("夏" + suffix, AUTUMN, "2026-06-01", "2026-08-31"), ("秋" + suffix, AUTUMN, "2026-09-01", AUTUMN),
                     ("冬" + suffix, WINTER, "2025-12-01", WINTER), ("春" + suffix, WINTER, "2025-03-01", "2025-05-31"),
                     ("秋" + suffix, WINTER, "2025-09-01", "2025-11-30"), ("冬" + suffix, FRI, "2026-12-01", FRI),
                     ("秋" + suffix, FRI, "2026-09-01", "2026-11-30"), ("冬" + suffix, YEAR_END, "2026-12-01", YEAR_END),
                     ("冬" + suffix, FIRST, "2025-12-01", "2026-02-28"), ("春" + suffix, FIRST, FIRST, FIRST),
                     ("冬" + suffix, LEAP, "2023-12-01", LEAP), ("冬" + suffix, NEW_YEAR, "2025-12-01", NEW_YEAR),
                     ("冬" + suffix, "2026-02-28", "2025-12-01", "2026-02-28"), ("春" + suffix, "2026-02-28", "2025-03-01", "2025-05-31")]
        self.check(rows)

    def test_a_season_of_a_named_year_is_the_whole_season(self):
        self.check([("今年春天", FRI, "2026-03-01", "2026-05-31"), ("今年春季", SPRING, "2026-03-01", "2026-05-31"),
                    ("去年夏天", FRI, "2025-06-01", "2025-08-31"), ("去年秋天", FRI, "2025-09-01", "2025-11-30"),
                    ("去年冬天", FRI, "2025-12-01", "2026-02-28"), ("前年冬天", FRI, "2024-12-01", "2025-02-28"),
                    ("前年冬天", "2025-06-01", "2023-12-01", "2024-02-29"), ("前年冬季", LEAP, "2022-12-01", "2023-02-28"),
                    ("今年冬天", FRI, "2026-12-01", "2027-02-28"), ("今年冬天", WINTER, "2026-12-01", "2027-02-28"),
                    ("今年夏天", SPRING, "2026-06-01", "2026-08-31"), ("去年冬天", "2023-06-01", "2022-12-01", "2023-02-28"),
                    ("去年春季", WINTER, "2025-03-01", "2025-05-31"), ("前年夏季", FRI, "2024-06-01", "2024-08-31")])
        self.assertTrue(found("今年冬天", WINTER).future)
        self.assertFalse(found("今年冬天", FRI).future)
        self.assertTrue(found("今年夏天", SPRING).future)
        self.assertFalse(found("去年夏天", SPRING).future)

    def test_the_longer_phrase_wins_over_the_year(self):
        self.assertEqual(found("去年夏天", FRI).span, (0, 4))
        self.assertEqual(rng("去年夏天", FRI), ("2025-06-01", "2025-08-31"))


class ChineseYearParts(Table):
    def test_the_start_middle_and_end_of_a_year(self):
        self.check([("年初", FRI, "2026-01-01", "2026-02-28"), ("今年年初", FRI, "2026-01-01", "2026-02-28"),
                    ("去年年初", FRI, "2025-01-01", "2025-02-28"), ("前年年初", FRI, "2024-01-01", "2024-02-29"),
                    ("年初", LEAP, "2024-01-01", LEAP), ("年中", FRI, "2026-06-01", "2026-07-31"),
                    ("去年年中", FRI, "2025-06-01", "2025-07-31"), ("今年年中", FRI, "2026-06-01", "2026-07-31"),
                    ("年底", FRI, "2026-11-01", "2026-12-31"), ("年末", FRI, "2026-11-01", "2026-12-31"),
                    ("去年年底", FRI, "2025-11-01", "2025-12-31"), ("前年年末", FRI, "2024-11-01", "2024-12-31"),
                    ("年底", NEW_YEAR, "2026-11-01", "2026-12-31")])
        self.assertTrue(found("年底", NEW_YEAR).future)
        self.assertFalse(found("年初", FRI).future)

    def test_halves(self):
        self.check([("上半年", FRI, "2026-01-01", "2026-06-30"), ("下半年", FRI, "2026-07-01", "2026-12-31"),
                    ("今年上半年", FRI, "2026-01-01", "2026-06-30"), ("今年下半年", FRI, "2026-07-01", "2026-12-31"),
                    ("去年上半年", FRI, "2025-01-01", "2025-06-30"), ("去年下半年", FRI, "2025-07-01", "2025-12-31"),
                    ("前年上半年", FRI, "2024-01-01", "2024-06-30"), ("前年下半年", FRI, "2024-07-01", "2024-12-31"),
                    ("上半年", NEW_YEAR, "2026-01-01", "2026-06-30"), ("上半年", LEAP, "2024-01-01", "2024-06-30"),
                    # a half that has not begun yet, said alone, means last year's
                    ("下半年", SPRING, "2025-07-01", "2025-12-31"), ("下半年", WINTER, "2025-07-01", "2025-12-31"),
                    ("下半年", "2026-06-30", "2025-07-01", "2025-12-31"), ("下半年", "2026-07-01", "2026-07-01", "2026-12-31"),
                    ("下半年", SUMMER, "2026-07-01", "2026-12-31"), ("下半年", YEAR_END, "2026-07-01", "2026-12-31")])
        self.assertTrue(found("今年下半年", SPRING).future)
        self.assertFalse(found("下半年", SPRING).future)


class ChineseHolidays(Table):
    def test_holidays_are_the_most_recent_that_has_begun(self):
        rows = []
        for phrase in ("五一", "劳动节"):
            rows += [(phrase, FRI, "2026-05-01", "2026-05-05"), (phrase, SPRING, "2025-05-01", "2025-05-05"),
                     (phrase, "2026-05-01", "2026-05-01", "2026-05-05"), (phrase, LAST, "2025-05-01", "2025-05-05"),
                     (phrase, NEW_YEAR, "2025-05-01", "2025-05-05")]
        for phrase in ("国庆", "国庆节"):
            rows += [(phrase, FRI, "2026-10-01", "2026-10-07"), (phrase, SUMMER, "2025-10-01", "2025-10-07"),
                     (phrase, "2026-10-01", "2026-10-01", "2026-10-07"), (phrase, "2026-09-30", "2025-10-01", "2025-10-07")]
        for phrase in ("圣诞", "圣诞节"):
            rows += [(phrase, FRI, "2025-12-24", "2025-12-25"), (phrase, YEAR_END, "2026-12-24", "2026-12-25"),
                     (phrase, "2026-12-24", "2026-12-24", "2026-12-25"), (phrase, NEW_YEAR, "2025-12-24", "2025-12-25")]
        rows += [("元旦", FRI, NEW_YEAR, None), ("元旦", NEW_YEAR, NEW_YEAR, None), ("元旦", LEAP, "2024-01-01", None),
                 ("元旦", YEAR_END, NEW_YEAR, None)]
        self.check(rows)

    def test_the_longer_holiday_name_is_one_phrase(self):
        self.assertEqual(found("国庆节", FRI).span, (0, 3))
        self.assertEqual(found("圣诞节", FRI).span, (0, 3))
        self.assertEqual(found("劳动节", FRI).span, (0, 3))


class EnglishMonthsYearsSeasons(Table):
    def test_this_and_last_month(self):
        self.check([("this month", FRI, "2026-12-01", FRI), ("this month", FIRST, FIRST, FIRST),
                    ("this month", LEAP, "2024-02-01", LEAP), ("last month", FRI, "2026-11-01", "2026-11-30"),
                    ("last month", NEW_YEAR, "2025-12-01", "2025-12-31"), ("last month", FIRST, "2026-02-01", "2026-02-28"),
                    ("last month", "2024-03-15", "2024-02-01", "2024-02-29"), ("Last Month", FRI, "2026-11-01", "2026-11-30")])

    def test_n_months_ago(self):
        self.check([("3 months ago", FRI, "2026-09-01", "2026-09-30"), ("a month ago", FRI, "2026-11-01", "2026-11-30"),
                    ("one month ago", NEW_YEAR, "2025-12-01", "2025-12-31"), ("1 month ago", FRI, "2026-11-01", "2026-11-30"),
                    ("twelve months ago", FRI, "2025-12-01", "2025-12-31"), ("two months ago", NEW_YEAR, "2025-11-01", "2025-11-30")])

    def test_a_named_month_is_the_most_recent_that_has_begun(self):
        self.check([("in March", FRI, "2026-03-01", "2026-03-31"), ("In December", FRI, "2026-12-01", "2026-12-31"),
                    ("in january", FRI, "2026-01-01", "2026-01-31"), ("in December", FIRST, "2025-12-01", "2025-12-31"),
                    ("last March", "2026-05-10", "2026-03-01", "2026-03-31"), ("in May", "2026-05-10", "2026-05-01", "2026-05-31"),
                    ("in May", FRI, "2026-05-01", "2026-05-31"), ("in May", LAST, "2025-05-01", "2025-05-31"),
                    ("last May", FRI, "2026-05-01", "2026-05-31"), ("Last January", FRI, "2026-01-01", "2026-01-31"),
                    ("in February", LEAP, "2024-02-01", "2024-02-29"), ("in February", FIRST, "2026-02-01", "2026-02-28"),
                    ("in April", FIRST, "2025-04-01", "2025-04-30")])

    def test_this_year_and_last_year(self):
        self.check([("this year", FRI, "2026-01-01", FRI), ("earlier this year", FRI, "2026-01-01", FRI),
                    ("This Year", NEW_YEAR, NEW_YEAR, NEW_YEAR), ("this year", YEAR_END, "2026-01-01", YEAR_END),
                    ("last year", FRI, "2025-01-01", "2025-12-31"), ("last year", NEW_YEAR, "2025-01-01", "2025-12-31"),
                    ("last year", LEAP, "2023-01-01", "2023-12-31")])
        self.assertEqual(found("earlier this year", FRI).span, (0, 17))

    def test_n_years_ago(self):
        self.check([("2 years ago", FRI, "2024-01-01", "2024-12-31"), ("a year ago", FRI, "2025-01-01", "2025-12-31"),
                    ("three years ago", NEW_YEAR, "2023-01-01", "2023-12-31"), ("1 year ago", FRI, "2025-01-01", "2025-12-31"),
                    ("ten years ago", FRI, "2016-01-01", "2016-12-31")])

    def test_an_explicit_year_month_or_day(self):
        self.check([("in 2025", FRI, "2025-01-01", "2025-12-31"), ("In 2025", FRI, "2025-01-01", "2025-12-31"),
                    ("March 2025", FRI, "2025-03-01", "2025-03-31"), ("in March 2025", FRI, "2025-03-01", "2025-03-31"),
                    ("february 2024", FRI, "2024-02-01", "2024-02-29"), ("February 2025", FRI, "2025-02-01", "2025-02-28"),
                    ("2025-03-14", FRI, "2025-03-14", None), ("March 14, 2025", FRI, "2025-03-14", None),
                    ("March 14 2025", FRI, "2025-03-14", None), ("march 14", FRI, "2026-03-14", None),
                    ("March 14", FIRST, "2025-03-14", None), ("May 3", FRI, "2026-05-03", None),
                    ("May 3", LAST, "2025-05-03", None), ("May 2025", FRI, "2025-05-01", "2025-05-31"),
                    ("February 29", FRI, "2024-02-29", None), ("February 29, 2024", FRI, "2024-02-29", None),
                    ("December 4", FRI, FRI, None), ("December 5", FRI, "2025-12-05", None),
                    ("in 1900", FRI, "1900-01-01", "1900-12-31"), ("in 2199", FRI, "2199-01-01", "2199-12-31")])
        self.assertEqual(found("in March 2025", FRI).span, (0, 13))
        self.assertTrue(found("in 2027", FRI).future)

    def test_dates_that_do_not_exist_or_are_out_of_range_are_not_phrases(self):
        self.check_none(["February 30", "April 31", "February 29, 2025", "March 0", "in 1899", "in 2200", "March 14, 1899",
                         "March 32", "March 2200", "2025-02-30"])

    def test_may_alone_is_not_a_month(self):
        self.check_none(["may", "May", "I may go", "May the force be with you", "it may rain", "may 3rd", "mayor 3",
                         "marching", "in marching", "March", "march on", "in the march", "the may flower"])
        self.assertEqual(rng("in May", FRI), ("2026-05-01", "2026-05-31"))
        self.assertEqual(rng("last May", FRI), ("2026-05-01", "2026-05-31"))
        self.assertEqual(rng("May 3", FRI), ("2026-05-03", "2026-05-03"))
        self.assertEqual(rng("May 2025", FRI), ("2025-05-01", "2025-05-31"))

    def test_a_season_alone_or_with_this_is_the_most_recent_that_has_begun(self):
        rows = []
        for lead in ("", "this "):
            rows += [(lead + "spring", SPRING, "2026-03-01", SPRING), (lead + "summer", SPRING, "2025-06-01", "2025-08-31"),
                     (lead + "summer", SUMMER, "2026-06-01", SUMMER), (lead + "autumn", AUTUMN, "2026-09-01", AUTUMN),
                     (lead + "fall", AUTUMN, "2026-09-01", AUTUMN), (lead + "winter", FRI, "2026-12-01", FRI),
                     (lead + "winter", WINTER, "2025-12-01", WINTER), (lead + "winter", "2026-02-28", "2025-12-01", "2026-02-28"),
                     (lead + "Winter", LEAP, "2023-12-01", LEAP), (lead + "fall", FRI, "2026-09-01", "2026-11-30")]
        self.check(rows)

    def test_last_season_is_the_most_recent_that_has_ended(self):
        self.check([("last summer", SUMMER, "2025-06-01", "2025-08-31"), ("last summer", "2026-09-01", "2026-06-01", "2026-08-31"),
                    ("last winter", FRI, "2025-12-01", "2026-02-28"), ("last winter", WINTER, "2024-12-01", "2025-02-28"),
                    ("last winter", FIRST, "2025-12-01", "2026-02-28"), ("last winter", "2026-02-28", "2024-12-01", "2025-02-28"),
                    ("last spring", SPRING, "2025-03-01", "2025-05-31"), ("last autumn", AUTUMN, "2025-09-01", "2025-11-30"),
                    ("Last Fall", AUTUMN, "2025-09-01", "2025-11-30"), ("last spring", "2026-06-01", "2026-03-01", "2026-05-31"),
                    ("last winter", LEAP, "2022-12-01", "2023-02-28"), ("last winter", "2025-03-05", "2024-12-01", "2025-02-28")])

    def test_season_words_inside_other_words_are_not_phrases(self):
        self.check_none(["springs", "summery", "falling", "winters", "fallen", "unsummer"])


class ChineseFuzzy(Table):
    def test_recently(self):
        rows = []
        for phrase in ("最近", "近来", "这阵子", "这段时间", "这几天", "近期"):
            rows += [(phrase, FRI, "2026-11-20", FRI), (phrase, FIRST, "2026-02-15", FIRST), (phrase, NEW_YEAR, "2025-12-18", NEW_YEAR),
                     (phrase, LEAP, "2024-02-15", LEAP)]
        self.check(rows)

    def test_a_few_days_ago(self):
        rows = []
        for phrase in ("前几天", "前两天"):
            rows += [(phrase, FRI, "2026-11-27", "2026-12-03"), (phrase, FIRST, "2026-02-22", "2026-02-28"),
                     (phrase, NEW_YEAR, "2025-12-25", "2025-12-31")]
        self.check(rows)

    def test_a_while_ago(self):
        rows = []
        for phrase in ("前阵子", "前段时间", "前一阵", "前些日子", "前些天"):
            rows += [(phrase, FRI, "2026-10-05", "2026-11-26"), (phrase, FIRST, "2025-12-31", "2026-02-21"),
                     (phrase, NEW_YEAR, "2025-11-02", "2025-12-24")]
        self.check(rows)

    def test_none_of_them_is_in_the_future(self):
        for phrase in ("最近", "近期", "前几天", "前阵子", "这周", "这个月", "今年", "春天", "冬天"):
            for today in (FRI, FIRST, NEW_YEAR, YEAR_END, LEAP):
                with self.subTest(phrase=phrase, today=today):
                    got = found(phrase, today)
                    self.assertFalse(got.future)
                    self.assertLessEqual(got.end, day(today))


class ChineseFuture(Table):
    def test_tomorrow_and_after(self):
        self.check([("明天", FRI, "2026-12-05", None), ("明日", FRI, "2026-12-05", None), ("后天", FRI, "2026-12-06", None),
                    ("大后天", FRI, "2026-12-07", None), ("明天", YEAR_END, "2027-01-01", None), ("后天", YEAR_END, "2027-01-02", None),
                    ("大后天", LEAP, "2024-03-03", None), ("明天", LEAP, "2024-03-01", None)])
        for phrase in ("明天", "后天", "大后天"):
            self.assertTrue(found(phrase, FRI).future)

    def test_n_days_from_now(self):
        rows = []
        for phrase, iso in (("3天后", "2026-12-07"), ("3天之后", "2026-12-07"), ("三天后", "2026-12-07"), ("三天之后", "2026-12-07"),
                            ("过三天", "2026-12-07"), ("过3天", "2026-12-07"), ("过两天", "2026-12-06"), ("两天后", "2026-12-06"),
                            ("１天后", "2026-12-05"), ("二十天后", "2026-12-24"), ("999天后", "2029-08-29")):
            rows.append((phrase, FRI, iso, None))
        rows.append(("1天后", LEAP, "2024-03-01", None))
        self.check(rows)
        self.assertTrue(found("3天后", FRI).future)

    def test_n_days_from_now_needs_one_to_999(self):
        self.check_none(["0天后", "1000天后", "过0天"])

    def test_next_week(self):
        rows = []
        for phrase in ("下周", "下星期", "下个星期", "下礼拜"):
            rows += [(phrase, FRI, "2026-12-07", "2026-12-13"), (phrase, MON, "2026-12-07", "2026-12-13"),
                     (phrase, SUN, "2026-12-07", "2026-12-13"), (phrase, NEW_YEAR, "2026-01-05", "2026-01-11")]
        self.check(rows)
        self.assertTrue(found("下周", SUN).future)

    def test_a_weekday_of_next_week(self):
        names = {"一": "2026-12-07", "二": "2026-12-08", "三": "2026-12-09", "四": "2026-12-10", "五": "2026-12-11",
                 "六": "2026-12-12", "日": "2026-12-13", "天": "2026-12-13"}
        rows = []
        for prefix in ("下周", "下星期"):
            for name, iso in names.items():
                rows += [(prefix + name, FRI, iso, None), (prefix + name, SUN, iso, None)]
        self.check(rows)

    def test_next_weekend(self):
        for phrase in ("下周末", "下个周末"):
            self.check([(phrase, FRI, "2026-12-12", "2026-12-13"), (phrase, SUN, "2026-12-12", "2026-12-13")])

    def test_next_month_and_next_year(self):
        self.check([("下个月", FRI, "2027-01-01", "2027-01-31"), ("下月", FRI, "2027-01-01", "2027-01-31"),
                    ("下个月", LAST, "2026-05-01", "2026-05-31"), ("下个月", "2026-01-31", "2026-02-01", "2026-02-28"),
                    ("下个月", "2023-01-31", "2023-02-01", "2023-02-28"), ("下个月", "2024-01-31", "2024-02-01", "2024-02-29"),
                    ("明年", FRI, "2027-01-01", "2027-12-31"), ("明年", LEAP, "2025-01-01", "2025-12-31"),
                    ("明年", "2023-05-05", "2024-01-01", "2024-12-31")])
        self.assertTrue(found("下个月", FRI).future)
        self.assertTrue(found("明年", FRI).future)


class EnglishFuzzyAndFuture(Table):
    def test_recently(self):
        rows = []
        for phrase in ("recently", "lately", "these days", "the past few days", "Recently", "THESE DAYS"):
            rows += [(phrase, FRI, "2026-11-20", FRI), (phrase, FIRST, "2026-02-15", FIRST), (phrase, NEW_YEAR, "2025-12-18", NEW_YEAR)]
        self.check(rows)

    def test_the_other_day(self):
        rows = []
        for phrase in ("the other day", "a few days ago", "a couple of days ago", "The Other Day"):
            rows += [(phrase, FRI, "2026-11-27", "2026-12-03"), (phrase, FIRST, "2026-02-22", "2026-02-28")]
        self.check(rows)

    def test_a_while_ago(self):
        rows = []
        for phrase in ("a while ago", "a while back", "A While Back"):
            rows += [(phrase, FRI, "2026-10-05", "2026-11-26"), (phrase, FIRST, "2025-12-31", "2026-02-21")]
        self.check(rows)

    def test_tomorrow(self):
        self.check([("tomorrow", FRI, "2026-12-05", None), ("Tomorrow", YEAR_END, "2027-01-01", None),
                    ("the day after tomorrow", FRI, "2026-12-06", None), ("the day after tomorrow", YEAR_END, "2027-01-02", None),
                    ("tomorrow", LEAP, "2024-03-01", None)])
        self.assertTrue(found("tomorrow", FRI).future)

    def test_in_n_days(self):
        self.check([("in 3 days", FRI, "2026-12-07", None), ("in two days", FRI, "2026-12-06", None),
                    ("in 12 days", FRI, "2026-12-16", None), ("In Twelve Days", FRI, "2026-12-16", None),
                    ("in 1 day", FRI, "2026-12-05", None), ("in 999 days", FRI, "2029-08-29", None)])
        self.assertTrue(found("in 3 days", FRI).future)
        self.check_none(["in 0 days", "in 1000 days"])

    def test_next(self):
        self.check([("next week", FRI, "2026-12-07", "2026-12-13"), ("next week", SUN, "2026-12-07", "2026-12-13"),
                    ("next Monday", FRI, "2026-12-07", None), ("next sunday", FRI, "2026-12-13", None),
                    ("Next Wednesday", MON, "2026-12-09", None), ("next weekend", FRI, "2026-12-12", "2026-12-13"),
                    ("next month", FRI, "2027-01-01", "2027-01-31"), ("next month", "2024-01-31", "2024-02-01", "2024-02-29"),
                    ("next year", FRI, "2027-01-01", "2027-12-31"), ("Next Year", LEAP, "2025-01-01", "2025-12-31")])
        for phrase in ("next week", "next Monday", "next weekend", "next month", "next year"):
            self.assertTrue(found(phrase, FRI).future)


class Negatives(Table):
    def test_chinese_that_is_not_a_date_phrase(self):
        self.check_none(["上次", "那天", "那时候", "以前", "之前", "后来", "刚才", "早上", "晚上", "春节", "中秋", "端午",
                         "元宵", "生日", "我三十岁了", "你多大了", "","   ", "hello", "没有日期的一句话"])

    def test_text_with_no_phrase_is_none_for_any_today(self):
        for today in (FRI, MON, SUN, FIRST, LAST, NEW_YEAR, YEAR_END, LEAP):
            self.check_none(["上次那件事", "what happened then", "那天晚上"], today)


class Precedence(unittest.TestCase):
    def test_the_first_phrase_in_the_text_wins(self):
        self.assertEqual(rng("昨天和前天", FRI), ("2026-12-03", "2026-12-03"))
        self.assertEqual(rng("前天和昨天", FRI), ("2026-12-02", "2026-12-02"))
        self.assertEqual(rng("yesterday and last week", FRI), ("2026-12-03", "2026-12-03"))
        self.assertEqual(rng("last week or yesterday", FRI), ("2026-11-23", "2026-11-29"))
        self.assertEqual(rng("我上周三和昨天都在忙", FRI), ("2026-11-25", "2026-11-25"))

    def test_at_one_position_the_longest_match_wins(self):
        self.assertEqual(rng("上周三", FRI), ("2026-11-25", "2026-11-25"))
        self.assertEqual(rng("上周末", FRI), ("2026-11-28", "2026-11-29"))
        self.assertEqual(rng("上上周", FRI), ("2026-11-16", "2026-11-22"))
        self.assertEqual(rng("这周末", FRI), ("2026-12-05", "2026-12-06"))
        self.assertEqual(rng("大前天", FRI), ("2026-12-01", "2026-12-01"))
        self.assertEqual(rng("the day before yesterday", FRI), ("2026-12-02", "2026-12-02"))
        self.assertEqual(rng("last weekend", FRI), ("2026-11-28", "2026-11-29"))

    def test_spans(self):
        got = found("我昨天去了公园", FRI)
        self.assertEqual(got.span, (1, 3))
        got = found("what did we do last week?", FRI)
        self.assertEqual(got.span, (15, 24))
        self.assertEqual("what did we do last week?"[slice(*got.span)], "last week")
        got = found("上周三我们聊了什么", FRI)
        self.assertEqual("上周三我们聊了什么"[slice(*got.span)], "上周三")
        got = found("on Monday", FRI)
        self.assertEqual(got.span, (0, 9))

    def test_the_range_is_a_frozen_pair_of_days(self):
        got = found("昨天", FRI)
        self.assertIsInstance(got.start, datetime.date)
        self.assertIsInstance(got.end, datetime.date)
        self.assertLessEqual(got.start, got.end)
        with self.assertRaises(Exception):
            got.start = day(FRI)

    def test_a_date_that_does_not_exist_is_no_phrase_and_the_next_phrase_answers(self):
        self.assertEqual(rng("2月30日之后是昨天", FRI), ("2026-12-03", "2026-12-03"))
        self.assertEqual(rng("February 30 or tomorrow", FRI), ("2026-12-05", "2026-12-05"))
        self.assertIsNone(found("2月30日", FRI))  # the shorter "2月" inside it is not a phrase either
        self.assertIsNone(found("2025-13-01", FRI))

    def test_a_phrase_inside_a_longer_phrase_never_answers_for_it(self):
        self.assertEqual(rng("2025年3月14日", FRI), ("2025-03-14", "2025-03-14"))  # not "2025年", not "3月"
        self.assertEqual(rng("去年夏天", FRI), ("2025-06-01", "2025-08-31"))        # not "去年"
        self.assertEqual(rng("in March 2025", FRI), ("2025-03-01", "2025-03-31"))   # not "in March"
        self.assertEqual(rng("earlier this year", FRI), ("2026-01-01", FRI))
        self.assertEqual(rng("上个月底", FRI), ("2026-11-21", "2026-11-30"))        # not "上个月"

    def test_anything_but_text_is_none(self):
        self.assertIsNone(dates.find_range(None, day(FRI)))
        self.assertIsNone(dates.find_range(b"yesterday", day(FRI)))
        self.assertIsNone(dates.find_range("", day(FRI)))

    def test_hostile_input_is_answered_fast(self):
        near = ["上上上", "上周上", "last weeklast ", "2025-13-01 ", "2月30日", "March ", "in ", "a few days ", "十二十二",
                "二十三十", "123", "今年今年", "the day before ", "0天前", "1000天前", "May May 3 ", "fall ", "周", "a ",
                "2025年13月", "三三三三", "month ago ", "yesterdays ", "of days ago ", " ", "一一一天", "an hour ",
                "1 day 2 days ", "not a phrase ", "0 days ago ", "February 30 ", "在", "mon", "this", "月", "年",
                "4月31日 "]
        found("warm up", FRI)
        for unit in near:
            text = (unit * 2000)[:2000]
            self.assertEqual(len(text), 2000)
            best = 1e9
            for _ in range(3):  # the best of three: a slow machine pause must not fail a correct parser
                started = time.perf_counter()
                found(text, FRI)
                best = min(best, time.perf_counter() - started)
            with self.subTest(unit=unit):
                self.assertLess(best, 0.05)

    def test_only_the_first_2000_characters_are_read(self):
        self.assertIsNone(found("啊" * 2000 + "昨天", FRI))
        self.assertIsNotNone(found("啊" * 1990 + "昨天", FRI))
        self.assertIsNone(found("a" * 1999 + " yesterday", FRI))


if __name__ == "__main__":
    unittest.main()
