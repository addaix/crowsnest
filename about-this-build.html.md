# About this build

This documentation was built on **2026-12-24 16:57 UTC** from commit 06b28b7 on branch main, for **crowsnest 0.0.478** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 06b28b7c53cc73ee75eb8c8e46b5055aa242e650 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51628437857                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 06b28b7c53cc73ee75eb8c8e46b5055aa242e650 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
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

Latest release: 0.0.478, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout 06b28b7c53cc73ee75eb8c8e46b5055aa242e650
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
