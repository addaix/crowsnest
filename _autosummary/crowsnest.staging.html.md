# crowsnest.staging

A folder of files made here before they are sent: one run at a time, whole files only.

What [`crowsnest.question_pages`](crowsnest.question_pages.html.md#module-crowsnest.question_pages) and [`crowsnest.session_logs`](crowsnest.session_logs.html.md#module-crowsnest.session_logs) share. The files are
private: they are made readable by their owner alone, and never seen half written.

### Functions

| [`one_at_a_time`](#crowsnest.staging.one_at_a_time)(folder)   | An exclusive lock on the folder for one run, where the platform has one: a scheduled publish and a manual one would otherwise sweep each other's pages.   |
|--------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`replace`](#crowsnest.staging.replace)(target, text)   | Write `text` to `target` through a private temp file of this run's own (mode 0600), unless it already says exactly that.                                  |

### crowsnest.staging.one_at_a_time(folder)

An exclusive lock on the folder for one run, where the platform has one: a
scheduled publish and a manual one would otherwise sweep each other’s pages.

### crowsnest.staging.replace(target, text)

Write `text` to `target` through a private temp file of this run’s own (mode
0600), unless it already says exactly that.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)
