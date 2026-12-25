# About this build

This documentation was built on **2026-12-25 18:12 UTC** from commit ce55a14 on branch main, for **crowsnest 0.0.496** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | ce55a14c0318643646d7875e375bc3a6cab2ed76 |
| Branch              | main                                     |
| Tags at this commit | 0.0.496                                  |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/crowsnest      |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/crowsnest                                                              |
| Run          | 51826411299                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 0247ec55cda40e4acc36c280ee0b9e7d2d43146a (in the history of the built commit) |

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

Latest release: 0.0.496, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/crowsnest && cd crowsnest
git checkout ce55a14c0318643646d7875e375bc3a6cab2ed76
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
