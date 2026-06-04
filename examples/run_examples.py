"""Run the Python implementations of the Greenhouses Modelica examples."""

from greenflux.systems.examples import (
    run_global_system_1,
    run_global_system_2,
    run_greenhouse_1,
    run_greenhouse_2,
)


def main() -> None:
    for result in (run_greenhouse_1(), run_greenhouse_2()):
        print(
            f"{result.name}: heating={result.heating_kwh_m2:.2f} kWh/m2, "
            f"lighting={result.lighting_kwh_m2:.2f} kWh/m2, "
            f"peak={result.peak_heating_w_m2:.1f} W/m2, "
            f"mean_abs_error={result.mean_abs_temperature_error_k:.3f} K, "
            f"issues={len(result.validation_issues)}"
        )

    for result in (run_global_system_1(), run_global_system_2()):
        print(
            f"{result.name}: gas={result.gas_chp_kwh:.0f} kWh, "
            f"CHP_el={result.electric_chp_kwh:.0f} kWh, "
            f"HP_el={result.electric_hp_kwh:.0f} kWh, "
            f"aux_th={result.auxiliary_thermal_kwh:.0f} kWh, "
            f"buy={result.electric_buy_kwh:.0f} kWh, "
            f"sell={result.electric_sell_kwh:.0f} kWh, "
            f"issues={len(result.validation_issues) + len(result.greenhouse.validation_issues)}"
        )


if __name__ == "__main__":
    main()
