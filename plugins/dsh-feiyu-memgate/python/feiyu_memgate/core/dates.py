"""Date phrases: the words that name a period ("上周", "去年夏天", "last month", "March 2025") as a range of days.

`find_range(text, today)` finds the first date phrase of `text` and says which days it means. The table of
phrases is in docs/dates.md. Weeks start on Monday; every range is a pair of calendar days, both included.

How it works: every phrase of the table is one regular expression with a small function that turns what it
matched into a range. All the expressions are run over the text once; the match that starts first wins, and at
one position the longest ("上周三" is one phrase, not "上周"; "去年夏天" not "去年"). A match that names a day
that does not exist (2 月 30 日) is not a phrase, and it also hides the shorter matches inside it. Every
expression is built from bounded repeats and literal alternatives, so none of them can backtrack badly, and the
text is cut to its first MAX_CHARS characters first.

A pure function: no clock (the caller says what today is), no locale, no I/O. Standard library only.
"""
import calendar
import datetime
import re
from dataclasses import dataclass

MAX_CHARS = 2000
MIN_YEAR = 1900
MAX_YEAR = 2199
MAX_COUNT = 999  # the biggest N of "N天前", "N weeks ago" and the like


@dataclass(frozen=True)
class DateRange:
    """The days a phrase means: `start` to `end`, both included (start <= end). `span` is where the phrase stands
    in the text, as (begin, end) character offsets; `future` is True when `start` is after today."""
    start: datetime.date
    end: datetime.date
    span: tuple[int, int]
    future: bool


# ---------------------------------------------------------------- numbers

_DIGIT = "[0-9０-９]"
_CN_DIGIT = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN = "(?:[二三四五六七八九]十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二两三四五六七八九])"


def _number(name, digits=3):
    """The pattern of a number written with digits (half or full width) or with Chinese numerals (一 to 九十九),
    captured as `name`. A run of digits is read whole: the digits of a longer number are not a number."""
    return "(?<!%s)(?P<%s>%s{1,%d}|%s)" % (_DIGIT, name, _DIGIT, digits, _CN)


def _value(text):
    """The integer a captured number stands for."""
    if text.isdecimal():
        return int(text)
    if "十" in text:
        tens, _, ones = text.partition("十")
        return (_CN_DIGIT[tens] if tens else 1) * 10 + (_CN_DIGIT[ones] if ones else 0)
    return _CN_DIGIT[text]


def _count(match, name="n"):
    """N of a phrase like "N天前", or None when it is outside 1..MAX_COUNT."""
    value = _value(match.group(name))
    return value if 1 <= value <= MAX_COUNT else None


_ENGLISH_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_EN_COUNT = "(?P<n>[0-9]{1,3}|%s)" % "|".join(_ENGLISH_NUMBERS)


def _en_count(match):
    """N of "N days ago" and the like (digits, one to twelve, or None for "a" / "an" which is 1); None when
    outside 1..MAX_COUNT."""
    word = match.group("n")
    if word is None:
        return 1
    value = int(word) if word.isdecimal() else _ENGLISH_NUMBERS[word.lower()]
    return value if 1 <= value <= MAX_COUNT else None


# ---------------------------------------------------------------- calendar helpers

def _days(first, last=None):
    return first, first if last is None else last


def _monday(today):
    return today - datetime.timedelta(days=today.weekday())


def _week(today, weeks):
    """Monday to Sunday of the week `weeks` weeks after this one (negative: before)."""
    monday = _monday(today) + datetime.timedelta(weeks=weeks)
    return monday, monday + datetime.timedelta(days=6)


def _weekday(today, weeks, index):
    day = _monday(today) + datetime.timedelta(weeks=weeks, days=index)
    return day, day


def _weekend(today, weeks):
    monday = _monday(today) + datetime.timedelta(weeks=weeks)
    return monday + datetime.timedelta(days=5), monday + datetime.timedelta(days=6)


def _last_day(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def _month(year, month):
    """The whole month: its first and last day."""
    return datetime.date(year, month, 1), _last_day(year, month)


def _month_by(today, months):
    """The whole month `months` months after the one `today` is in (negative: before)."""
    year, index = divmod(today.year * 12 + today.month - 1 + months, 12)
    return _month(year, index + 1)


def _recent_month(today, month):
    """The most recent whole month `month` that has begun: this year's, or last year's when it is still to come."""
    return _month(today.year if month <= today.month else today.year - 1, month)


def _recent_day(today, month, number):
    """The most recent day `month`/`number` that is not after today; None when no year has such a day."""
    if number > calendar.monthrange(2000, month)[1]:  # 2000 is a leap year: only 29 February is a rare day
        return None
    for year in range(today.year, today.year - 9, -1):
        try:
            day = datetime.date(year, month, number)
        except ValueError:
            continue
        if day <= today:
            return day
    return None


def _year(year):
    """The whole year, None outside MIN_YEAR..MAX_YEAR (the years a phrase may name)."""
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    return datetime.date(year, 1, 1), datetime.date(year, 12, 31)


def _part_of_month(month, part):
    """The first ten days, the middle ten days or the rest of `month` (first and last day)."""
    first, last = month
    if part == "初":
        return first, first.replace(day=10)
    if part == "中":
        return first.replace(day=11), first.replace(day=20)
    return first.replace(day=21), last


_SEASONS = {"春": 3, "夏": 6, "秋": 9, "冬": 12}  # the month each season begins in (a season is three months)
_EN_SEASONS = {"spring": "春", "summer": "夏", "autumn": "秋", "fall": "秋", "winter": "冬"}


def _season(year, name):
    """The whole season that begins in `year` (a winter runs on into February of the next year)."""
    first = _SEASONS[name]
    last = first + 2
    end = _last_day(year, last) if last <= 12 else _last_day(year + 1, last - 12)
    return datetime.date(year, first, 1), end


def _season_now(today, name):
    """The most recent season of this name that has begun, up to today when it is still going on."""
    begun = [span for span in (_season(year, name) for year in (today.year, today.year - 1)) if span[0] <= today]
    start, end = max(begun)
    return start, min(end, today)


def _season_ended(today, name):
    """The most recent season of this name that has ended (a season that ends today is still going on)."""
    for year in range(today.year, today.year - 4, -1):
        start, end = _season(year, name)
        if end < today:
            return start, end
    return None


def _holiday(today, month, first, last):
    """The most recent run of days `first`..`last` of `month` that has begun."""
    for year in (today.year, today.year - 1):
        start = datetime.date(year, month, first)
        if start <= today:
            return start, datetime.date(year, month, last)
    return None


_CN_WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_EN_WEEKDAY = {name: index for index, name in enumerate(
    ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}


# ---------------------------------------------------------------- the rules

_RULES: list = []  # (compiled pattern, function(match, today) -> (start, end) or None), in priority order


def _rule(pattern, english=False):
    """Register the function below as the meaning of `pattern`. The pattern is wrapped so that finditer() reports
    a match at every position where it fits, also inside another match; English patterns are case-insensitive
    (ASCII only) and need a word boundary on both sides."""
    if english:
        compiled = re.compile(r"(?<![A-Za-z0-9])(?=(%s)(?![A-Za-z0-9]))" % pattern, re.IGNORECASE | re.ASCII)
    else:
        compiled = re.compile("(?=(%s))" % pattern)

    def register(function):
        _RULES.append((compiled, function))
        return function
    return register


# -- Chinese: days

@_rule("今天|今日")
def _cn_today(m, today):
    return _days(today)


@_rule("昨天|昨日|昨晚|昨夜")
def _cn_yesterday(m, today):
    return _days(today - datetime.timedelta(days=1))


@_rule("大前天")
def _cn_three_days_ago(m, today):
    return _days(today - datetime.timedelta(days=3))


@_rule("前天")
def _cn_day_before(m, today):
    return _days(today - datetime.timedelta(days=2))


@_rule(_number("n") + "天(?:之前|以前|前)")
def _cn_days_ago(m, today):
    n = _count(m)
    return None if n is None else _days(today - datetime.timedelta(days=n))


# -- Chinese: weeks

@_rule("(?:这个|这|本)(?:周|星期|礼拜)")
def _cn_this_week(m, today):
    return _monday(today), today


@_rule("上(?:周|星期|个星期|礼拜|个礼拜)")
def _cn_last_week(m, today):
    return _week(today, -1)


@_rule("上上(?:周|星期|个星期|礼拜)")
def _cn_week_before_last(m, today):
    return _week(today, -2)


@_rule(_number("n") + "(?:周|个星期|个礼拜)前")
def _cn_weeks_ago(m, today):
    n = _count(m)
    return None if n is None else _week(today, -n)


@_rule("上(?:周|星期|礼拜)(?P<d>[一二三四五六日天])")
def _cn_last_week_day(m, today):
    return _weekday(today, -1, _CN_WEEKDAY[m.group("d")])


@_rule("(?:这周|本周|周|星期|礼拜)(?P<d>[一二三四五六日天])")
def _cn_this_week_day(m, today):
    return _weekday(today, 0, _CN_WEEKDAY[m.group("d")])


@_rule("上(?:个)?周末")
def _cn_last_weekend(m, today):
    return _weekend(today, -1)


@_rule("(?:这周末|这个周末|周末)")
def _cn_this_weekend(m, today):
    return _weekend(today, 0)


# -- Chinese: months

@_rule("这个月|本月")
def _cn_this_month(m, today):
    return today.replace(day=1), today


@_rule("上个月|上月")
def _cn_last_month(m, today):
    return _month_by(today, -1)


@_rule("上上个月")
def _cn_month_before_last(m, today):
    return _month_by(today, -2)


@_rule("下个月|下月")
def _cn_next_month(m, today):
    return _month_by(today, 1)


@_rule(_number("n") + "个月前")
def _cn_months_ago(m, today):
    n = _count(m)
    return None if n is None else _month_by(today, -n)


_PARTS = "(?P<part>月初|月中|月底|月末)"
_MONTH_WORD = {"这个": 0, "本": 0, "上上个": -2, "上个": -1, "上": -1, "下个": 1, "下": 1}


@_rule("(?P<p>这个|本|上上个|上个|上|下个|下)" + _PARTS)
def _cn_part_of_a_month(m, today):
    return _part_of_month(_month_by(today, _MONTH_WORD[m.group("p")]), m.group("part")[1])


@_rule(_number("n") + "个月前" + _PARTS)
def _cn_part_of_a_month_ago(m, today):
    n = _count(m)
    return None if n is None else _part_of_month(_month_by(today, -n), m.group("part")[1])


@_rule(_PARTS)
def _cn_part_of_this_month(m, today):
    return _part_of_month(_month_by(today, 0), m.group("part")[1])


@_rule(_number("m", 2) + "月份?")
def _cn_a_month(m, today):
    month = _value(m.group("m"))
    return _recent_month(today, month) if 1 <= month <= 12 else None


@_rule(_number("m", 2) + "月" + _number("d", 2) + "[日号]")
def _cn_a_day(m, today):
    month, number = _value(m.group("m")), _value(m.group("d"))
    if not (1 <= month <= 12 and number >= 1):
        return None
    day = _recent_day(today, month, number)
    return None if day is None else _days(day)


# -- Chinese: years

@_rule("今年")
def _cn_this_year(m, today):
    return today.replace(month=1, day=1), today


@_rule("去年")
def _cn_last_year(m, today):
    return _year(today.year - 1)


@_rule("前年")
def _cn_year_before_last(m, today):
    return _year(today.year - 2)


@_rule(_number("n") + "年前")
def _cn_years_ago(m, today):
    n = _count(m)
    return None if n is None else _year(today.year - n)


_YEAR_WORD = {"今年": 0, "去年": -1, "前年": -2}


@_rule("(?P<y>今年|去年|前年)" + _number("m", 2) + "月份?")
def _cn_a_month_of_a_year(m, today):
    month = _value(m.group("m"))
    return _month(today.year + _YEAR_WORD[m.group("y")], month) if 1 <= month <= 12 else None


def _explicit(year, month, number):
    """The range of an explicit year, year and month, or year, month and day (the last two may be None)."""
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    if month is None:
        return _year(year)
    if not 1 <= month <= 12:
        return None
    if number is None:
        return _month(year, month)
    return _days(datetime.date(year, month, number))


@_rule("(?<!%s)(?P<y>%s{4})年(?:%s月份?(?:%s[日号])?)?" % (_DIGIT, _DIGIT, _number("m", 2), _number("d", 2)))
def _cn_an_explicit_date(m, today):
    month, number = m.group("m"), m.group("d")
    return _explicit(_value(m.group("y")), None if month is None else _value(month),
                     None if number is None else _value(number))


@_rule("(?<![0-9])(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})(?![0-9])")
def _an_iso_date(m, today):
    return _explicit(int(m.group("y")), int(m.group("m")), int(m.group("d")))


@_rule("(?P<y>今年|去年|前年)?(?P<s>[春夏秋冬])(?:天|季)")
def _cn_a_season(m, today):
    name, year = m.group("s"), m.group("y")
    if year is None:
        return _season_now(today, name)
    return _season(today.year + _YEAR_WORD[year], name)


@_rule("(?P<y>今年|去年|前年)?(?P<p>年初|年中|年底|年末)")
def _cn_part_of_a_year(m, today):
    year = today.year + _YEAR_WORD.get(m.group("y"), 0)
    part = m.group("p")
    if part == "年初":
        return datetime.date(year, 1, 1), _last_day(year, 2)
    if part == "年中":
        return datetime.date(year, 6, 1), datetime.date(year, 7, 31)
    return datetime.date(year, 11, 1), datetime.date(year, 12, 31)


@_rule("(?P<y>今年|去年|前年)?(?P<h>[上下])半年")
def _cn_half_a_year(m, today):
    name = m.group("y")
    if name is not None:
        year = today.year + _YEAR_WORD[name]
    elif m.group("h") == "下" and datetime.date(today.year, 7, 1) > today:
        year = today.year - 1  # this year's second half has not begun yet
    else:
        year = today.year
    if m.group("h") == "上":
        return datetime.date(year, 1, 1), datetime.date(year, 6, 30)
    return datetime.date(year, 7, 1), datetime.date(year, 12, 31)


# -- Chinese: the recent past, and the future

@_rule("最近|近来|这阵子|这段时间|这几天|近期")
def _cn_recently(m, today):
    return today - datetime.timedelta(days=14), today


@_rule("前几天|前两天")
def _cn_the_other_day(m, today):
    return today - datetime.timedelta(days=7), today - datetime.timedelta(days=1)


@_rule("前阵子|前段时间|前一阵|前些日子|前些天")
def _cn_a_while_ago(m, today):
    return today - datetime.timedelta(days=60), today - datetime.timedelta(days=8)


@_rule("明天|明日")
def _cn_tomorrow(m, today):
    return _days(today + datetime.timedelta(days=1))


@_rule("后天")
def _cn_day_after_tomorrow(m, today):
    return _days(today + datetime.timedelta(days=2))


@_rule("大后天")
def _cn_three_days_on(m, today):
    return _days(today + datetime.timedelta(days=3))


@_rule(_number("n") + "天(?:之后|后)")
def _cn_days_on(m, today):
    n = _count(m)
    return None if n is None else _days(today + datetime.timedelta(days=n))


@_rule("过" + _number("n") + "天")
def _cn_in_days(m, today):
    n = _count(m)
    return None if n is None else _days(today + datetime.timedelta(days=n))


@_rule("下(?:周|星期|个星期|礼拜)")
def _cn_next_week(m, today):
    return _week(today, 1)


@_rule("下(?:周|星期)(?P<d>[一二三四五六日天])")
def _cn_next_week_day(m, today):
    return _weekday(today, 1, _CN_WEEKDAY[m.group("d")])


@_rule("下(?:个)?周末")
def _cn_next_weekend(m, today):
    return _weekend(today, 1)


@_rule("明年")
def _cn_next_year(m, today):
    return _year(today.year + 1)


# -- Chinese: holidays

@_rule("元旦")
def _cn_new_year(m, today):
    return _holiday(today, 1, 1, 1)


@_rule("五一|劳动节")
def _cn_may_day(m, today):
    return _holiday(today, 5, 1, 5)


@_rule("国庆节|国庆")
def _cn_national_day(m, today):
    return _holiday(today, 10, 1, 7)


@_rule("圣诞节|圣诞")
def _cn_christmas(m, today):
    return _holiday(today, 12, 24, 25)


# -- English: days and weeks

@_rule("today", english=True)
def _en_today(m, today):
    return _days(today)


@_rule("yesterday|last\\s{1,3}night", english=True)
def _en_yesterday(m, today):
    return _days(today - datetime.timedelta(days=1))


@_rule("the\\s{1,3}day\\s{1,3}before\\s{1,3}yesterday", english=True)
def _en_day_before(m, today):
    return _days(today - datetime.timedelta(days=2))


@_rule("(?:%s\\s{1,3}days?|an?\\s{1,3}day)\\s{1,3}ago" % _EN_COUNT, english=True)
def _en_days_ago(m, today):
    n = _en_count(m)
    return None if n is None else _days(today - datetime.timedelta(days=n))


@_rule("this\\s{1,3}week", english=True)
def _en_this_week(m, today):
    return _monday(today), today


@_rule("last\\s{1,3}week", english=True)
def _en_last_week(m, today):
    return _week(today, -1)


@_rule("(?:%s\\s{1,3}weeks?|an?\\s{1,3}week)\\s{1,3}ago" % _EN_COUNT, english=True)
def _en_weeks_ago(m, today):
    n = _en_count(m)
    return None if n is None else _week(today, -n)


_EN_DAY_NAMES = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"


@_rule("last\\s{1,3}(?P<d>%s)" % _EN_DAY_NAMES, english=True)
def _en_last_week_day(m, today):
    return _weekday(today, -1, _EN_WEEKDAY[m.group("d").lower()])


@_rule("(?:on|this)\\s{1,3}(?P<d>%s)" % _EN_DAY_NAMES, english=True)
def _en_this_week_day(m, today):
    return _weekday(today, 0, _EN_WEEKDAY[m.group("d").lower()])


@_rule("last\\s{1,3}weekend", english=True)
def _en_last_weekend(m, today):
    return _weekend(today, -1)


@_rule("this\\s{1,3}weekend|the\\s{1,3}weekend", english=True)
def _en_this_weekend(m, today):
    return _weekend(today, 0)


# -- English: months, years, seasons

_EN_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                   "november", "december")
_EN_MONTHS = "(?P<m>%s)" % "|".join(_EN_MONTH_NAMES)


def _en_month(m):
    return _EN_MONTH_NAMES.index(m.group("m").lower()) + 1


@_rule("this\\s{1,3}month", english=True)
def _en_this_month(m, today):
    return today.replace(day=1), today


@_rule("last\\s{1,3}month", english=True)
def _en_last_month(m, today):
    return _month_by(today, -1)


@_rule("(?:%s\\s{1,3}months?|an?\\s{1,3}month)\\s{1,3}ago" % _EN_COUNT, english=True)
def _en_months_ago(m, today):
    n = _en_count(m)
    return None if n is None else _month_by(today, -n)


@_rule("(?:in|last)\\s{1,3}" + _EN_MONTHS, english=True)
def _en_a_month(m, today):
    return _recent_month(today, _en_month(m))


@_rule("this\\s{1,3}year|earlier\\s{1,3}this\\s{1,3}year", english=True)
def _en_this_year(m, today):
    return today.replace(month=1, day=1), today


@_rule("last\\s{1,3}year", english=True)
def _en_last_year(m, today):
    return _year(today.year - 1)


@_rule("(?:%s\\s{1,3}years?|an?\\s{1,3}year)\\s{1,3}ago" % _EN_COUNT, english=True)
def _en_years_ago(m, today):
    n = _en_count(m)
    return None if n is None else _year(today.year - n)


@_rule("in\\s{1,3}(?P<y>[0-9]{4})", english=True)
def _en_in_a_year(m, today):
    return _explicit(int(m.group("y")), None, None)


@_rule("(?:in\\s{1,3})?%s\\s{1,3}(?P<y>[0-9]{4})" % _EN_MONTHS, english=True)
def _en_a_month_of_a_year(m, today):
    return _explicit(int(m.group("y")), _en_month(m), None)


@_rule("%s\\s{1,3}(?P<d>[0-9]{1,2})(?:,?\\s{1,3}(?P<y>[0-9]{4}))?" % _EN_MONTHS, english=True)
def _en_a_day(m, today):
    month, number, year = _en_month(m), int(m.group("d")), m.group("y")
    if number < 1:
        return None
    if year is not None:
        return _explicit(int(year), month, number)
    day = _recent_day(today, month, number)
    return None if day is None else _days(day)


@_rule("(?:(?P<k>last|this)\\s{1,3})?(?P<s>spring|summer|autumn|fall|winter)", english=True)
def _en_a_season(m, today):
    name = _EN_SEASONS[m.group("s").lower()]
    if (m.group("k") or "").lower() == "last":
        return _season_ended(today, name)
    return _season_now(today, name)


# -- English: the recent past, and the future

@_rule("recently|lately|these\\s{1,3}days|the\\s{1,3}past\\s{1,3}few\\s{1,3}days", english=True)
def _en_recently(m, today):
    return today - datetime.timedelta(days=14), today


@_rule("the\\s{1,3}other\\s{1,3}day|a\\s{1,3}few\\s{1,3}days\\s{1,3}ago|a\\s{1,3}couple\\s{1,3}of\\s{1,3}days\\s{1,3}ago",
       english=True)
def _en_the_other_day(m, today):
    return today - datetime.timedelta(days=7), today - datetime.timedelta(days=1)


@_rule("a\\s{1,3}while\\s{1,3}(?:ago|back)", english=True)
def _en_a_while_ago(m, today):
    return today - datetime.timedelta(days=60), today - datetime.timedelta(days=8)


@_rule("tomorrow", english=True)
def _en_tomorrow(m, today):
    return _days(today + datetime.timedelta(days=1))


@_rule("the\\s{1,3}day\\s{1,3}after\\s{1,3}tomorrow", english=True)
def _en_day_after_tomorrow(m, today):
    return _days(today + datetime.timedelta(days=2))


@_rule("in\\s{1,3}%s\\s{1,3}days?" % _EN_COUNT, english=True)
def _en_in_days(m, today):
    n = _en_count(m)
    return None if n is None else _days(today + datetime.timedelta(days=n))


@_rule("next\\s{1,3}week", english=True)
def _en_next_week(m, today):
    return _week(today, 1)


@_rule("next\\s{1,3}(?P<d>%s)" % _EN_DAY_NAMES, english=True)
def _en_next_week_day(m, today):
    return _weekday(today, 1, _EN_WEEKDAY[m.group("d").lower()])


@_rule("next\\s{1,3}weekend", english=True)
def _en_next_weekend(m, today):
    return _weekend(today, 1)


@_rule("next\\s{1,3}month", english=True)
def _en_next_month(m, today):
    return _month_by(today, 1)


@_rule("next\\s{1,3}year", english=True)
def _en_next_year(m, today):
    return _year(today.year + 1)


# ---------------------------------------------------------------- finding

def _candidates(text):
    """[(start, -length, rule index, match)] of every place a rule fits, in text order."""
    found = []
    for index, (pattern, _function) in enumerate(_RULES):
        for match in pattern.finditer(text):
            begin, end = match.span(1)
            found.append((begin, begin - end, index, match))
    found.sort(key=lambda item: item[:3])
    return found


def find_range(text, today):
    """The first date phrase of `text` as a DateRange, or None when there is none.

    `today` is a datetime.date. Of several phrases the first in the text wins; at one position the longest.
    Only the first MAX_CHARS characters are read."""
    if not isinstance(text, str) or not text:
        return None
    text = text[:MAX_CHARS]
    blocked = 0
    for begin, negative_length, index, match in _candidates(text):
        if begin < blocked:
            continue
        end = begin - negative_length
        try:
            days = _RULES[index][1](match, today)
        except (ValueError, OverflowError):
            days = None  # a date that does not exist (or is out of the calendar): not a phrase
        if days is None:
            blocked = end
            continue
        start, last = days
        return DateRange(start=start, end=last, span=(begin, end), future=start > today)
    return None
