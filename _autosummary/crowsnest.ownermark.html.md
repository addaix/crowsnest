# crowsnest.ownermark

The owner’s mark: a signature that says an intent came by its source’s own path (#486).

A document is the owner’s when its `source` is in `[courier] owner_sources`, and any
local process can write that field. With `[courier] owner_keys` naming a source’s
public key, the field is not enough: the document must also carry a `mark`, an Ed25519
signature over its own fields made by the writer that holds the private key (the
connector’s process), which the courier checks. The courier holds only the public key,
so no crowsnest command on its machine can make a mark; a forger has to take the private
key from the writer.

A mark is one line, `1.<at>.<nonce>.<signature>`: the version, when it was made
(`YYYYMMDDTHHMMSSZ`), 16 random bytes as hex, and the signature as unpadded base64url
over [`payload()`](#crowsnest.ownermark.payload), which covers `kind`, `session`, `home`, `text` and
`source` as [`crowsnest.intents.put()`](crowsnest.intents.html.md#crowsnest.intents.put) stores them, with the time and the nonce. The
courier takes a mark at most [`MAX_AGE`](#crowsnest.ownermark.MAX_AGE) old when it first sees it, and each nonce
once ([`check()`](#crowsnest.ownermark.check) reports the nonce; the courier keeps the ones it took).

A mark may also name the courier it is for (`dest`, #510): the name
goes into the signed bytes, never into the mark’s text, so the mark’s shape is the same.
A courier with `[courier] mark_destination` checks every mark over its own name, so a
mark made for another courier holding the same public key, or for none, does not check
there; one with no destination checks as before, and refuses a mark made for a name.
With no destination, [`payload()`](#crowsnest.ownermark.payload) is byte for byte what it always was.

Keys are 32 raw bytes, written as standard base64: [`new_key()`](#crowsnest.ownermark.new_key) makes a pair. The
signing needs the `cryptography` package (`pip install crowsnest[marks]`); without
it [`check()`](#crowsnest.ownermark.check) answers why, so an unchecked mark is never taken for a good one.

### Module Attributes

| [`VERSION`](#crowsnest.ownermark.VERSION)   | The mark's format; a mark of another version never checks.                                                          |
|------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------|
| [`MAX_AGE`](#crowsnest.ownermark.MAX_AGE)   | long enough for a machine that slept overnight, short enough that the nonces it keeps cover every mark it can take. |
| [`SKEW`](#crowsnest.ownermark.SKEW)      | How far in the future a mark's time may be, for clocks that differ a little.                                        |
| [`DEST`](#crowsnest.ownermark.DEST)      | what `[courier] mark_destination` and a signer's `dest` hold.                                                       |

### Functions

| [`check`](#crowsnest.ownermark.check)(doc, public, \*[, now, dest])   | Whether `doc`'s `mark` was made for exactly these fields with the private key of `public`, at most [`MAX_AGE`](#crowsnest.ownermark.MAX_AGE) before `now`, for the courier `dest` names (`""`: a mark made for none): a [`Checked`](#crowsnest.ownermark.Checked), true when it holds.   |
|----------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`destination`](#crowsnest.ownermark.destination)(name)                     | `name` as a destination (`""`: none), or a ValueError saying what one is.                                                                                                                                                                                                                                              |
| `key_bytes`(text, what)                                                                |                                                                                                                                                                                                                                                                                                                        |
| [`new_key`](#crowsnest.ownermark.new_key)()                             | A new key pair, `(private, public)`, each 32 bytes in standard base64.                                                                                                                                                                                                                                                 |
| [`nonce_of`](#crowsnest.ownermark.nonce_of)(mark)                        | The nonce of a mark in this module's shape, else `""`.                                                                                                                                                                                                                                                                 |
| [`payload`](#crowsnest.ownermark.payload)(doc, \*, at, nonce[, dest])   | The bytes a mark signs: the intent's fields that say what it asks of whom, and from which source, with the mark's time and nonce, as one canonical JSON line.                                                                                                                                                          |
| [`public_key_of`](#crowsnest.ownermark.public_key_of)(private)                | The public key that checks what `private` signs.                                                                                                                                                                                                                                                                       |
| [`sign`](#crowsnest.ownermark.sign)(doc, private, \*[, now, dest])   | The mark for `doc` (its fields as [`crowsnest.intents.put()`](crowsnest.intents.html.md#crowsnest.intents.put) stores them), made with `private`: what the source's own writer adds, never the courier.                                                                                              |

### Classes

| [`Checked`](#crowsnest.ownermark.Checked)([nonce, why])   | What [`check()`](#crowsnest.ownermark.check) found: `(nonce, why)`.   |
|--------------------------------------------------------------------------|----------------------------------------------------------------------------------------|

### *class* crowsnest.ownermark.Checked(nonce='', why='')

Bases: [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)

What [`check()`](#crowsnest.ownermark.check) found: `(nonce, why)`. `why` is empty when the mark holds.

### crowsnest.ownermark.DEST *= re.compile('[a-z0-9][a-z0-9_.@-]{0,63}\\\\Z')*

what `[courier] mark_destination` and a signer’s `dest` hold.

* **Type:**
  A destination’s name

### crowsnest.ownermark.MAX_AGE *= datetime.timedelta(days=1)*

long enough for a machine that
slept overnight, short enough that the nonces it keeps cover every mark it can take.

* **Type:**
  How old a mark may be when the courier first sees it

### crowsnest.ownermark.SKEW *= datetime.timedelta(seconds=300)*

How far in the future a mark’s time may be, for clocks that differ a little.

### crowsnest.ownermark.VERSION *= '1'*

The mark’s format; a mark of another version never checks.

### crowsnest.ownermark.check(doc, public, `*`, now=None, dest='')

Whether `doc`’s `mark` was made for exactly these fields with the private key
of `public`, at most [`MAX_AGE`](#crowsnest.ownermark.MAX_AGE) before `now`, for the courier `dest` names
(`""`: a mark made for none): a [`Checked`](#crowsnest.ownermark.Checked), true when it holds. Never raises;
every reason it refuses is a short phrase.

```pycon
>>> check({'kind': 'tell', 'session': 'cn', 'text': 'hi'}, 'AAAA').why
'no owner mark'
```

* **Return type:**
  [`Checked`](#crowsnest.ownermark.Checked)

### crowsnest.ownermark.destination(name)

`name` as a destination (`""`: none), or a ValueError saying what one is.

```pycon
>>> destination("mac"), destination("")
('mac', '')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.ownermark.new_key()

A new key pair, `(private, public)`, each 32 bytes in standard base64.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### crowsnest.ownermark.nonce_of(mark)

The nonce of a mark in this module’s shape, else `""`.

```pycon
>>> nonce_of('1.20260101T000000Z.' + 'a' * 32 + '.' + 'A' * 86) == 'a' * 32
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.ownermark.payload(doc, `*`, at, nonce, dest='')

The bytes a mark signs: the intent’s fields that say what it asks of whom, and from
which source, with the mark’s time and nonce, as one canonical JSON line.

```pycon
>>> payload({'kind': 'tell', 'session': 'cn', 'text': 'hi'}, at='t', nonce='n')
b'{"at":"t","home":"","kind":"tell","nonce":"n","session":"cn","source":"","text":"hi","v":"1"}'
>>> b'"of":"i1"' in payload({'kind': 'approve', 'of': 'i1'}, at='t', nonce='n')
True
>>> b'"dest":"mac"' in payload({'kind': 'tell'}, at='t', nonce='n', dest='mac')
True
```

* **Return type:**
  [`bytes`](https://docs.python.org/3/builtins/stdtypes.html#bytes)

### crowsnest.ownermark.public_key_of(private)

The public key that checks what `private` signs.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### crowsnest.ownermark.sign(doc, private, `*`, now=None, dest='')

The mark for `doc` (its fields as [`crowsnest.intents.put()`](crowsnest.intents.html.md#crowsnest.intents.put) stores them),
made with `private`: what the source’s own writer adds, never the courier.
`dest` names the courier it is for (`[courier] mark_destination`).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
