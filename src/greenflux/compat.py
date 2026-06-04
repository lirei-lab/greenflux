"""Optional compatibility with rebase-energy/energydatamodel."""

from dataclasses import dataclass

try:
    from energydatamodel.bases import NodeAsset as _NodeAsset
    from energydatamodel.heatpump import HeatPump as _EnergyDataModelHeatPump

    ENERGYDATAMODEL_AVAILABLE = True
except ModuleNotFoundError:
    ENERGYDATAMODEL_AVAILABLE = False

    @dataclass(repr=False, kw_only=True)
    class _NodeAsset:
        name: str | None = None

    @dataclass(repr=False, kw_only=True)
    class _EnergyDataModelHeatPump(_NodeAsset):
        capacity: float | None = None
        cop: float | None = None
        energy_source: str | None = None


NodeAsset = _NodeAsset
EnergyDataModelHeatPump = _EnergyDataModelHeatPump
