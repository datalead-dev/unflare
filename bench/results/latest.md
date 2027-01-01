| target | expect | old: reached | old: said solved | old: correct | old: s (median) | old: attempts | new: reached | new: said solved | new: correct | new: s (median) | new: attempts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| plain-example | pass | 3/3 | 3/3 | 3/3 | 0.15 | 0 | 3/3 | 3/3 | 3/3 | 0.14 | 0 |
| plain-wikipedia | pass | 3/3 | 3/3 | 3/3 | 1.22 | 0 | 3/3 | 3/3 | 3/3 | 0.58 | 0 |
| js-quotes | pass | 3/3 | 3/3 | 3/3 | 0.27 | 0 | 3/3 | 3/3 | 3/3 | 0.34 | 0 |
| cf-fronted-clear | pass | 3/3 | 3/3 | 3/3 | 1.51 | 0 | 3/3 | 3/3 | 3/3 | 0.99 | 0 |
| fixture-block-200 | block | 0/3 | 3/3 | 0/3 | 0.09 | 0 | 0/3 | 0/3 | 3/3 | 0.08 | 0 |
| fixture-widget-live | pass | 0/3 | 3/3 | 0/3 | 5.11 | 1 | 3/3 | 3/3 | 3/3 | 0.34 | 0 |
| turnstile-widget | pass | 2/2 | 2/2 | 2/2 | 7.44 | 2 | 2/2 | 2/2 | 2/2 | 0.67 | 1 |
| interstitial-nopecha | pass | 0/2 | 0/2 | 2/2 | 38.24 | 6 | 0/2 | 0/2 | 2/2 | 12.03 | 2.5 |
| interstitial-indeed | pass | 0/2 | 2/2 | 0/2 | 0.21 | 0 | 0/2 | 0/2 | 2/2 | 15.23 | 3 |
| interstitial-glassdoor | pass | 0/2 | 2/2 | 0/2 | 0.20 | 0 | 0/2 | 0/2 | 2/2 | 16.65 | 1.5 |

runs per target: 3
* **old**: 16/26 correct answers (10 false positives, 0 false negatives), median 0.60s per target; no target flipped between runs
* **new**: 26/26 correct answers (0 false positives, 0 false negatives), median 0.56s per target; no target flipped between runs
