# IVP Adaptive-Accuracy Audit (CAL-03)

14-window strided OOS audit: coarse 300 s explicit (`integration_substeps=1`) vs IVP (`RK45`, rtol 1e-6, atol 1e-9), `--max-periods 14 --stride-days 8`.

Reductions are IVP-vs-coarse-explicit RELATIVE reductions (positive = IVP reduces the needle/ringing). Not a sink/clip equivalence claim (Pitfall 3).

## HPS

### Venting-needle reduction (increment RMSE)

| variable | windows | coarse incr-RMSE | IVP incr-RMSE | abs. reduction | rel. reduction |
| --- | ---: | ---: | ---: | ---: | ---: |
| air_temperature_c | 14 | 0.5462 | 0.3871 | 0.1591 | 28.50% |
| relative_humidity_percent | 14 | 8.598 | 1.646 | 6.953 | 60.42% |
| vapour_pressure_pa | 14 | 173.3 | 50.28 | 123.1 | 50.59% |
| co2_ppm | 14 | 44.81 | 37.55 | 7.26 | 21.98% |

### Condensation-ringing reduction (supersaturation produced)

Coarse = explicit hard-clip magnitude removed; IVP = residual supersaturation above saturation (smooth relaxation sink, no hard clip). Both = total supersaturation the path produced.

| windows | coarse supersat (Pa) | IVP supersat (Pa) | abs. reduction (Pa) | rel. reduction |
| ---: | ---: | ---: | ---: | ---: |
| 14 | 3403 | 82.35 | 3321 | 68.45% |

## LED

### Venting-needle reduction (increment RMSE)

| variable | windows | coarse incr-RMSE | IVP incr-RMSE | abs. reduction | rel. reduction |
| --- | ---: | ---: | ---: | ---: | ---: |
| air_temperature_c | 14 | 0.5165 | 0.4503 | 0.06621 | 18.57% |
| relative_humidity_percent | 14 | 2.456 | 1.249 | 1.207 | 42.42% |
| vapour_pressure_pa | 14 | 74.23 | 48.65 | 25.58 | 31.46% |
| co2_ppm | 14 | 25.04 | 24.49 | 0.5457 | 4.05% |

### Condensation-ringing reduction (supersaturation produced)

Coarse = explicit hard-clip magnitude removed; IVP = residual supersaturation above saturation (smooth relaxation sink, no hard clip). Both = total supersaturation the path produced.

| windows | coarse supersat (Pa) | IVP supersat (Pa) | abs. reduction (Pa) | rel. reduction |
| ---: | ---: | ---: | ---: | ---: |
| 14 | 486.2 | 78.54 | 407.6 | 39.29% |

