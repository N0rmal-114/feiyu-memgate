# Task: tell the speaker's mood from one chat message

You are standing in for a small mood detector inside a chat companion. It sees one message the user just sent
(in Chinese) and nothing else, and answers with one label:

- `sad`: down, hurt, wronged, disappointed
- `angry`: angry, irritated, fed up with someone or something
- `anxious`: worried, nervous, unsure how something will turn out
- `tired`: exhausted, under pressure, worn out
- `lonely`: alone, wanting company, nobody to talk to
- `happy`: glad, excited, proud, wanting to share good news
- `none`: the speaker shows no clear mood of their own. A plain question, a practical remark, small talk, or a
  message about somebody else's feelings is `none`.

The mood may be stated or only implied by what happened. Label the speaker's own mood right now, from this one
message. When in doubt between a mood and `none`, answer `none`.

Your task message names input files and output files (one output per input). An input is a JSON object with
`items`, a list of `{"id", "text"}`. Judge each item on its own.

Write, for each input, its output file: a JSON object mapping every item id to one label. UTF-8, valid JSON,
every id present, nothing else in the file. Write files with your file tool, not with a shell command. Do not
create or change any other file. Do not run git. Do not read any other file.

Final message: one line per output: the path, how many items, and how many got each label. Quote no message.
