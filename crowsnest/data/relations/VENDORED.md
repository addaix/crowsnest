# What is vendored here

The relations page is one file that fetches nothing, so the libraries it uses are inlined from this folder. Each is copied as built, with its licence beside it, and each starts with a one-line notice (name, version, licence, copyright holder, address) that travels into every page built from it.

| File | From | Version | Licence |
|---|---|---|---|
| `cytoscape.min.js` | [cytoscape](https://github.com/cytoscape/cytoscape.js) | see the file's banner | MIT (`cytoscape.LICENSE`) |
| `labelled-rows.iife.js` | [`@zodal/ui-vanilla`](https://github.com/i2mint/zodal-ui-vanilla) `dist/labelled-rows.iife.js`, which bundles the label and swipe logic of [`@zodal/ui`](https://github.com/i2mint/zodal) | 0.4.0, built from commit `4f96f56` (with `@zodal/ui` 0.2.7, commit `ac29111`) | MIT, and Apache-2.0 for the bundled logic (`labelled-rows.LICENSE`, `labelled-rows.Apache-2.0.txt`) |
| `undo-toast.global.js`, `undo-toast.css` | [`undo-toast`](https://github.com/thorwhalen/undo-toast) `dist/undo-toast.global.js`, `dist/styles.css` | 0.6.0, built from commit `1664bca` | MIT (`undo-toast.LICENSE`) |

To refresh one: build the package at a released version (`pnpm build`) and copy the file over, update the version in the table, then run `python -m pytest tests/test_relations.py tests/test_relations_labels.py`. `tests/test_relations.py` checks that every vendored script can sit inside a `<script>` element; `tests/test_relations_labels.py` checks that each file starts with its notice and that the versions in this table are the ones the files name. `undo-toast` ships its build without a notice line: prepend `/*! undo-toast <version> · MIT · Copyright (c) <year> <holder> · <address> */` when copying it.

`labelled-rows.iife.js` defines the global `ZodalLabelledRows`; `undo-toast.global.js` defines `UndoToast`. `page.js` uses both through one small section (*labels*), so a page built without them still draws.
