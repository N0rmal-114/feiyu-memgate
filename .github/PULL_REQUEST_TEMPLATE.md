<!-- 中文或英文都可以。 Chinese or English, either is fine. -->

## 改了什么，为什么 / What changes, and why

<!-- 对应的 issue（如果有）：#  -->

## 怎么验证的 / How it was checked

<!-- 跑了哪些测试；行为有变化时，改之前和改之后各是什么。测量过效果的，写出数字和怎么测的。
     Which tests ran; for a change in behaviour, what it did before and after. If an effect was measured, the numbers and how. -->

## 核对 / Checklist

- [ ] `python -m unittest discover -s tests -t .` 全部通过；改了插件的，插件的测试也通过。 / All gateway tests pass, and the plugin tests if a plugin changed.
- [ ] 新的行为有测试；修 bug 先有一个能复现它的测试。 / New behaviour has a test; a bug fix starts with a test that reproduces the bug.
- [ ] `ruff check .` 和 `mypy` 通过（见 [docs/development.md](https://github.com/N0rmal-114/feiyu-memgate/blob/main/docs/development.md#规范和类型检查)）。 / `ruff check .` and `mypy` pass.
- [ ] 用户能看到的改动写进了 `CHANGELOG.md` 的“未发布”一节（没有就在最上面新建）。 / A change users can see is in the "未发布" (unreleased) section of `CHANGELOG.md`; add the section at the top if it is not there.
- [ ] 新的拼图在 `docs/pieces.md` 加了一行，新的设置在 `docs/configuration.md` 加了一行。 / A new piece has a row in `docs/pieces.md`, a new setting a row in `docs/configuration.md`.
- [ ] 网关和内置拼图没有引入第三方依赖。 / No third-party dependency was added to the gateway or the built-in pieces.
- [ ] 日志、错误信息和测试数据里没有查询词、记忆正文、令牌、密钥、真实的账号或个人信息。 / No query text, memory text, token, key, real account or personal information in logs, error messages or test data.
