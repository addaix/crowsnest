# crowsnest.secondyes

A second yes: a session asking its person to say again, typed in that session, what they
already said yes to elsewhere (their own conversation with their assistant, a marked
message). The person’s rule is that one yes is enough; this finds where a session asks
for another, so a check can fail before the person meets it.

The asks come from [`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told) (what a session told the person, split into
asks), never from a parser here. [`is_second_yes()`](#crowsnest.secondyes.is_second_yes) matches one ask’s words against
[`PATTERNS`](#crowsnest.secondyes.PATTERNS), which are data.

**Error costs** ([`COSTS`](#crowsnest.secondyes.COSTS)): a second yes missed is met by the person, who has said
many times that this is the friction they will not accept; a sentence wrongly counted is
one line in a check that someone reads and dismisses. So the patterns are wide: they catch
“one sentence from you, typed here” and “his own typed yes” and “confirm with him first”,
and accept that an ask which merely mentions typing is counted too.

```pycon
>>> is_second_yes("The to-try list still needs one sentence from you, typed here.")
True
>>> is_second_yes("Go ahead whenever you like.")
False
```

### Module Attributes

| [`COSTS`](#crowsnest.secondyes.COSTS)    | What each error costs, after later steps had their chance (the person reads the check): a missed second yes reaches the person; a false one is a line read and dismissed.   |
|-----------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`PATTERNS`](#crowsnest.secondyes.PATTERNS) | The words of an ask for a second yes, any one of which counts.                                                                                                              |

### Functions

| [`is_second_yes`](#crowsnest.secondyes.is_second_yes)(text)   | Whether `text` (one ask, as [`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told) cut it) asks for a second yes.                                                                                                                         |
|------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`second_yeses`](#crowsnest.secondyes.second_yeses)(told)    | The asks of one [`crowsnest.tools.told()`](crowsnest.tools.html.md#crowsnest.tools.told) answer that ask for a second yes: `[{"ask", "text", "since", "last", "state"}]`, an ask counted when its text or any wording joined to it (`also`) matches. |

### crowsnest.secondyes.COSTS *= {'false': 1, 'missed': 20}*

What each error costs, after later steps had their chance (the person reads the check):
a missed second yes reaches the person; a false one is a line read and dismissed.

### crowsnest.secondyes.PATTERNS *= (re.compile('\\\\btyped?\\\\b[^.\\\\n]{0,80}\\\\b(here|in this session|in (the|this|my) [\\\\w-]+ session)\\\\b', re.IGNORECASE), re.compile('\\\\b(own|a|one) typed\\\\b', re.IGNORECASE), re.compile('\\\\btyped (yes|word|sentence|reply)\\\\b', re.IGNORECASE), re.compile('\\\\b(one|a) (sentence|word) from (you|him|thor|them)\\\\b', re.IGNORECASE), re.compile("\\\\b(his|your|their|the owner'?s) own (yes|word|words|sentence)\\\\b", re.IGNORECASE), re.compile('\\\\bconfirm (it )?with (him|you|them|thor|the owner|your person|your human) first\\\\b', re.IGNORECASE), re.compile('\\\\b(a|his|your|their) relayed yes\\\\b', re.IGNORECASE), re.compile('\\\\bnot (his|your|their) (yes|approval)\\\\b', re.IGNORECASE))*

The words of an ask for a second yes, any one of which counts. Case is ignored.

### crowsnest.secondyes.is_second_yes(text)

Whether `text` (one ask, as [`crowsnest.told`](crowsnest.told.html.md#module-crowsnest.told) cut it) asks for a second yes.

```pycon
>>> is_second_yes("It waits for his own typed yes before the last step.")
True
>>> is_second_yes("Reply 'yes' if you want the report.")
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### crowsnest.secondyes.second_yeses(told)

The asks of one [`crowsnest.tools.told()`](crowsnest.tools.html.md#crowsnest.tools.told) answer that ask for a second yes:
`[{"ask", "text", "since", "last", "state"}]`, an ask counted when its text or any
wording joined to it (`also`) matches.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]
