# About this build

This documentation was built on **2026-12-21 03:01 UTC** from commit 55ad782 on branch main, for **crowsnest 0.0.377** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 55ad78213ae4ed2fedcd7e623612f7313095d4ea |
| Branch              | main                                     |
| Tags at this commit | 0.0.377                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 50717677679                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | a1d0b13b1edf640e56891267e140ff76ebc64a92 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.26  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                             |
|---------------|-----------------------------|
| theme         | auto (Sphinx theme shibuya) |
| accent        | #91390a                     |
| api_generator | autosummary                 |
| ignore        | tests/, scrap/, examples/   |
| agent_outputs | true                        |
| aggregates    | md                          |
| ai_artifacts  | true                        |

## Package on PyPI

Latest release: 0.0.377, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 55ad78213ae4ed2fedcd7e623612f7313095d4ea
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
