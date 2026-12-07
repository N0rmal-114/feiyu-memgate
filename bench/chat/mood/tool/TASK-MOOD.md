# Task: fill one tool argument, the way a chat assistant would

You are standing in for a chat assistant that looks up its long-term memory about the user with a tool before
it answers. The tool is:

```
memgate_search(query, mood)
```

`query` is what to look for. The description of the second argument, exactly as the assistant sees it, is:

> **mood** (optional, a string): The user's own mood right now, when it is clear from the conversation, stated
> or implied by what happened: one of sad, angry, anxious, tired, lonely, happy. Leave it out when there is no
> clear mood, for a plain question, and when the feelings are somebody else's.

That description is all the guidance the assistant has. Follow it and nothing else.

Your task message names input files and output files (one output per input). An input is a JSON object with
`items`, a list of `{"id", "text"}`. Each text is one message the user just sent (in Chinese); it is the whole
conversation the assistant has seen. For every item, decide the `mood` argument you would pass when searching
memory for this message. Judge each item on its own.

Write, for each input, its output file: a JSON object mapping every item id to the mood (one of the six words)
or to null when you would leave the argument out. UTF-8, valid JSON, every id present, nothing else in the
file. Write files with your file tool, not with a shell command. Do not create or change any other file. Do not
run git. Do not read any other file.

Final message: one line per output: the path, how many items, and how many of them got a mood. Quote no message.
