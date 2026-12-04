# Date phrases: what each one means

One table, used three times: by the people who write and review the `dated` test cases, by the parser in the
gateway (`feiyu_memgate.core.dates`), and by its tests. `today` is the day the sentence is said. Weeks start on
Monday. Every range is a pair of calendar days, both ends included.

## Chinese

| Phrase (and its variants) | Range |
|---|---|
| 今天 / 今日 | today |
| 昨天 / 昨日 / 昨晚 / 昨夜 | today - 1 |
| 前天 | today - 2 |
| 大前天 | today - 3 |
| N天前 / N天之前 / N天以前 (N written with digits or Chinese numerals, 1 to 999; 两 counts as 2) | that one day |
| 这周 / 本周 / 这星期 / 这个星期 / 这礼拜 / 这个礼拜 | Monday of this week to today |
| 上周 / 上星期 / 上个星期 / 上礼拜 / 上个礼拜 | Monday to Sunday of the week before this one |
| 上上周 / 上上星期 / 上上个星期 / 上上礼拜 | Monday to Sunday two weeks before this one |
| N周前 / N个星期前 / N个礼拜前 | Monday to Sunday of the week N weeks before this one |
| 上周X / 上星期X / 上礼拜X (X is 一 二 三 四 五 六 日 天) | that weekday of the week before this one |
| 这周X / 本周X / 周X / 星期X / 礼拜X | that weekday of this week (also when it is still to come) |
| 上周末 / 上个周末 | Saturday and Sunday of the week before this one |
| 这周末 / 这个周末 / 周末 | Saturday and Sunday of this week |
| 这个月 / 本月 | the 1st of this month to today |
| 上个月 / 上月 | the whole month before this one |
| 上上个月 | the whole month two before this one |
| N个月前 | the whole month N months before this one |
| 月初 (alone or after one of the month phrases; alone it means this month) | the 1st to the 10th of that month |
| 月中 | the 11th to the 20th |
| 月底 / 月末 | the 21st to the last day |
| X月 / X月份 (X is 1 to 12 in digits or Chinese numerals) | the most recent such month that has begun: this year's when X is not after the current month, otherwise last year's |
| X月Y日 / X月Y号 | that day, the most recent one that is not after today |
| 今年 | 1 January of this year to today |
| 去年 | the whole year before this one |
| 前年 | the whole year two before this one |
| N年前 | the whole year N years before this one |
| 去年X月 / 前年X月 / 今年X月 | that month of that year |
| YYYY年 / YYYY年X月 / YYYY年X月Y日 / YYYY-MM-DD | that year, month or day |
| 春天 / 春季, 夏天 / 夏季, 秋天 / 秋季, 冬天 / 冬季 | spring is March to May, summer June to August, autumn September to November, winter December to February of the next year. Alone: the most recent such season that has begun (the one going on now ends today) |
| 今年春天, 去年夏天, 前年冬天 and so on | that season of that year (a winter is named by the year it begins in: 去年冬天 runs from 1 December of last year to the end of February this year) |
| 年初 (alone, or after 今年 / 去年 / 前年) | January and February of that year (alone: this year) |
| 年中 | June and July |
| 年底 / 年末 | November and December |
| 上半年 / 下半年 (alone, or after 今年 / 去年 / 前年) | January to June / July to December (alone: this year's; a half that has not begun yet means last year's) |
| 元旦 | 1 January, the most recent one |
| 五一 / 劳动节 | 1 to 5 May, the most recent that has begun |
| 国庆 / 国庆节 | 1 to 7 October, the most recent that has begun |
| 圣诞 / 圣诞节 | 24 and 25 December, the most recent that has begun |
| 最近 / 近来 / 这阵子 / 这段时间 / 这几天 / 近期 | today - 14 to today |
| 前几天 / 前两天 | today - 7 to today - 1 |
| 前阵子 / 前段时间 / 前一阵 / 前些日子 / 前些天 | today - 60 to today - 8 |
| 明天 / 明日, 后天, 大后天 | today + 1, + 2, + 3 |
| N天后 / N天之后 / 过N天 | that one day |
| 下周 / 下星期 / 下个星期 / 下礼拜 | Monday to Sunday of the week after this one |
| 下周X / 下星期X | that weekday of the week after this one |
| 下周末 / 下个周末 | Saturday and Sunday of the week after this one |
| 下个月 / 下月 | the whole month after this one |
| 明年 | the whole year after this one |

A range that ends "today" when it is still going on (这周, 这个月, 今年, the season going on now, 最近) never
reaches into the future.

Not a date phrase (the parser leaves these alone, and a case must not rely on them): 上次, 那天, 那时候, 以前,
之前, 后来, 刚才, 早上 / 晚上 without a day, lunar festivals (春节, 中秋, 端午, 元宵), 生日, ages.

## English (case does not matter)

| Phrase | Range |
|---|---|
| today | today |
| yesterday / last night | today - 1 |
| the day before yesterday | today - 2 |
| N days ago (N in digits, or one to twelve in words, or "a" / "an") | that one day |
| this week | Monday of this week to today |
| last week | Monday to Sunday of the week before this one |
| N weeks ago / a week ago | Monday to Sunday of the week N weeks before this one |
| last Monday ... last Sunday | that weekday of the week before this one |
| on Monday ... on Sunday / this Monday ... | that weekday of this week |
| last weekend / this weekend / the weekend | Saturday and Sunday of that week |
| this month | the 1st of this month to today |
| last month | the whole month before this one |
| N months ago / a month ago | the whole month N months before this one |
| in January ... in December / last January ... | the most recent such month that has begun ("last March" in May means this year's March) |
| this year / earlier this year | 1 January to today |
| last year | the whole year before this one |
| N years ago / a year ago | the whole year N years before this one |
| in 2025 / March 2025 / 2025-03-14 / March 14 / March 14, 2025 | that year, month or day (a day without a year: the most recent one that is not after today) |
| spring, summer, autumn / fall, winter, with "last" or "this" or alone | as in Chinese; "last summer" is the most recent summer that has ended |
| recently / lately / these days / the past few days | today - 14 to today |
| the other day / a few days ago / a couple of days ago | today - 7 to today - 1 |
| a while ago / a while back | today - 60 to today - 8 |
| tomorrow, the day after tomorrow | today + 1, + 2 |
| in N days | that one day |
| next week, next Monday ..., next weekend, next month, next year | as in Chinese |
