import dataclasses
import json
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest
from bluesky import plan_stubs as bps
from bluesky import preprocessors as bpp
from bluesky.run_engine import RunEngine
from bluesky.simulators import RunEngineSimulator, assert_message_and_return_remaining
from bluesky.utils import Msg, MsgGenerator
from dodal.devices.aperturescatterguard import ApertureValue
from dodal.devices.backlight import InOut
from dodal.devices.eiger import EigerDetector
from dodal.devices.smargon import CombinedMove
from dodal.devices.xbpm_feedback import Pause
from ophyd_async.core import get_mock_put

from mx_bluesky.common.experiment_plans.inner_plans.do_fgs import ZOCALO_STAGE_GROUP
from mx_bluesky.common.parameters.constants import OavConstants, PlanNameConstants
from mx_bluesky.common.parameters.gridscan import (
    GridScanParams,
    SpecifiedThreeDGridScan,
)
from mx_bluesky.hyperion.blueapi.mixins import TopNByMaxCountSelection
from mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan import (
    create_parameters_for_grid_detection,
    pin_centre_then_gridscan_plan,
)
from mx_bluesky.hyperion.experiment_plans.pin_centre_then_xray_centre import (
    pin_tip_centre_then_xray_centre,
)
from mx_bluesky.hyperion.parameters.constants import CONST
from mx_bluesky.hyperion.parameters.device_composites import (
    HyperionGridDetectThenXRayCentreComposite,
)
from mx_bluesky.hyperion.parameters.gridscan import (
    PinTipCentreThenXrayCentre,
)
from tests.unit_tests.beamlines.i24.serial.conftest import fake_generator

from ...conftest import raw_params_from_file
from .conftest import FLYSCAN_RESULT_MED


def pin_centre_then_gridscan_plan_wrapper(
    composite: HyperionGridDetectThenXRayCentreComposite,
    parameters: PinTipCentreThenXrayCentre,
    oav_config_file: str = OavConstants.OAV_CONFIG_JSON,
) -> MsgGenerator:
    eiger: EigerDetector = composite.eiger

    eiger.set_detector_parameters(parameters.detector_params)

    def pin_centre_flyscan_then_fetch_results() -> MsgGenerator:
        yield from pin_centre_then_gridscan_plan(composite, parameters, oav_config_file)

    yield from pin_centre_flyscan_then_fetch_results()


@pytest.fixture
def pin_tip_centre_then_xray_centre_params(
    tmp_path,
) -> PinTipCentreThenXrayCentre:
    params = raw_params_from_file(
        "tests/test_data/parameter_json_files/good_test_pin_centre_then_xray_centre_parameters.json",
        tmp_path,
    )
    params = PinTipCentreThenXrayCentre(**params)
    return params


@pytest.fixture
def pin_tip_centre_then_xray_centre_params_with_patched_create_params(
    test_three_d_grid_params: SpecifiedThreeDGridScan,
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
):
    with patch(
        "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.create_parameters_for_grid_detection"
    ) as mock_create_params:
        pin_tip_centre_then_xray_centre_params.set_specified_grid_params(
            test_three_d_grid_params
        )
        mock_create_params.return_value = pin_tip_centre_then_xray_centre_params
        yield pin_tip_centre_then_xray_centre_params


def test_create_parameters_for_grid_detection_creates_parameters(
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
):
    grid_detect_params = create_parameters_for_grid_detection(
        pin_tip_centre_then_xray_centre_params
    )

    assert grid_detect_params.exposure_time_s == 0.1


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.detect_grid_and_do_gridscan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo",
    new=MagicMock(),
)
def test_pin_centre_then_gridscan_plan_runs_correctly(
    mock_detect_and_do_gridscan: MagicMock,
    mock_pin_tip_centre: MagicMock,
    pin_tip_centre_then_xray_centre_params_with_patched_create_params: PinTipCentreThenXrayCentre,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    test_config_files,
    run_engine: RunEngine,
):
    run_engine(
        pin_centre_then_gridscan_plan(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params_with_patched_create_params,
            test_config_files["oav_config_json"],
        )
    )

    mock_detect_and_do_gridscan.assert_called_once()
    mock_pin_tip_centre.assert_called_once()


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.detect_grid_and_do_gridscan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo",
    new=MagicMock(),
)
def test_pin_centre_then_gridscan_plan_activates_ispyb_callback_before_pin_tip_centre_plan(
    mock_detect_grid_and_do_gridscan,
    mock_pin_tip_centre_plan,
    sim_run_engine: RunEngineSimulator,
    pin_tip_centre_then_xray_centre_params_with_patched_create_params: PinTipCentreThenXrayCentre,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    test_config_files,
):
    mock_detect_grid_and_do_gridscan.return_value = iter(
        [Msg("detect_grid_and_do_gridscan")]
    )
    mock_pin_tip_centre_plan.return_value = iter([Msg("pin_tip_centre_plan")])

    msgs = sim_run_engine.simulate_plan(
        pin_centre_then_gridscan_plan(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params_with_patched_create_params,
            test_config_files["oav_config_json"],
        )
    )

    msgs = assert_message_and_return_remaining(
        msgs,
        lambda msg: (
            msg.command == "open_run"
            and "GridDetectAndScanISPyBCallback" in msg.kwargs["activate_callbacks"]
        ),
    )
    msgs = assert_message_and_return_remaining(
        msgs, lambda msg: msg.command == "pin_tip_centre_plan"
    )
    msgs = assert_message_and_return_remaining(
        msgs, lambda msg: msg.command == "detect_grid_and_do_gridscan"
    )
    assert_message_and_return_remaining(msgs, lambda msg: msg.command == "close_run")


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.detect_grid_and_do_gridscan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo",
    new=MagicMock(),
)
def test_pin_centre_then_gridscan_plan_sets_up_backlight_and_aperture(
    mock_detect_grid_and_do_gridscan,
    mock_pin_tip_centre_plan,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    sim_run_engine: RunEngineSimulator,
    pin_tip_centre_then_xray_centre_params_with_patched_create_params: PinTipCentreThenXrayCentre,
    test_config_files,
):
    mock_detect_grid_and_do_gridscan.return_value = iter(
        [Msg("detect_grid_and_do_gridscan")]
    )
    mock_pin_tip_centre_plan.return_value = iter([Msg("pin_tip_centre_plan")])

    msgs = sim_run_engine.simulate_plan(
        pin_centre_then_gridscan_plan(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params_with_patched_create_params,
            test_config_files["oav_config_json"],
        )
    )

    msgs = assert_message_and_return_remaining(
        msgs,
        lambda msg: (
            msg.command == "set"
            and msg.obj.name == "backlight"
            and msg.args == (InOut.IN,)
            and msg.kwargs["group"] == CONST.WAIT.READY_FOR_OAV
        ),
    )
    msgs = assert_message_and_return_remaining(
        msgs,
        lambda msg: (
            msg.command == "set"
            and msg.obj
            == hyperion_grid_detect_xrc_devices.aperture_scatterguard.selected_aperture
            and msg.args == (ApertureValue.OUT_OF_BEAM,)
            and msg.kwargs["group"] == CONST.WAIT.READY_FOR_OAV
        ),
    )

    msgs = assert_message_and_return_remaining(
        msgs, lambda msg: msg.command == "pin_tip_centre_plan"
    )


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.detect_grid_and_do_gridscan",
    autospec=True,
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo",
    new=MagicMock(),
)
def test_pin_centre_then_gridscan_plan_goes_to_the_starting_chi_and_phi(
    mock_detect_grid_and_do_gridscan,
    mock_pin_tip_centre_plan,
    sim_run_engine: RunEngineSimulator,
    pin_tip_centre_then_xray_centre_params_with_patched_create_params: PinTipCentreThenXrayCentre,
    test_config_files,
    hyperion_grid_detect_xrc_devices,
):
    params = pin_tip_centre_then_xray_centre_params_with_patched_create_params
    mock_detect_grid_and_do_gridscan.return_value = iter(
        [Msg("detect_grid_and_do_gridscan")]
    )
    mock_pin_tip_centre_plan.return_value = iter([Msg("pin_tip_centre_plan")])

    params.phi_start_deg = (expected_phi := 30)
    params.chi_start_deg = (expected_chi := 50)

    msgs = sim_run_engine.simulate_plan(
        pin_centre_then_gridscan_plan(
            hyperion_grid_detect_xrc_devices,
            params,
            test_config_files["oav_config_json"],
        )
    )

    msgs = assert_message_and_return_remaining(
        msgs,
        lambda msg: (
            msg.command == "set"
            and msg.obj.name == "gonio"
            and msg.args[0] == CombinedMove(phi=expected_phi, chi=expected_chi)
            and msg.kwargs["group"] == CONST.WAIT.READY_FOR_OAV
        ),
    )

    msgs = assert_message_and_return_remaining(
        msgs, lambda msg: msg.command == "pin_tip_centre_plan"
    )


@pytest.mark.parametrize("transmission_frac", [1, 0.5, 0.25])
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan"
)
@patch(
    "mx_bluesky.common.experiment_plans.common_grid_detect_then_xray_centre_plan.grid_detection_plan"
)
@patch(
    "mx_bluesky.common.experiment_plans.common_flyscan_xray_centre_plan.run_gridscan"
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo",
    new=MagicMock(),
)
def test_pin_tip_centre_then_xray_centre_sets_transmission_fraction_and_xbpm_is_paused_and_both_reverted(
    mock_run_gridscan: MagicMock,
    mock_grid_detection_plan: MagicMock,
    mock_pin_tip_centre_plan: MagicMock,
    grid_detection_callback_with_detected_grid,
    transmission_frac: float,
    sim_run_engine: RunEngineSimulator,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
):
    pin_tip_centre_then_xray_centre_params.transmission_frac = transmission_frac

    msgs = sim_run_engine.simulate_plan(
        pin_centre_then_gridscan_plan_wrapper(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params,
        )
    )
    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: (
            msg.command == "set"
            and msg.obj.name == "xbpm_feedback-pause_feedback"
            and msg.args[0] == Pause.PAUSE
        ),
    )
    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: (
            msg.command == "set"
            and msg.obj.name == "attenuator"
            and msg.args[0] == transmission_frac
        ),
    )
    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: (
            msg.command == "set"
            and msg.obj.name == "xbpm_feedback-pause_feedback"
            and msg.args[0] == Pause.RUN
        ),
    )
    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: (
            msg.command == "set" and msg.obj.name == "attenuator" and msg.args[0] == 1.0
        ),
    )


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    new=MagicMock(),
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.detect_grid_and_do_gridscan",
    new=MagicMock(),
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo"
)
def test_pin_centre_then_gridscan_plan_stages_and_unstages_zocalo_and_gets_results(
    mock_fetch_results_and_move: MagicMock,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    sim_run_engine: RunEngineSimulator,
    pin_tip_centre_then_xray_centre_params_with_patched_create_params: PinTipCentreThenXrayCentre,
):
    msgs = sim_run_engine.simulate_plan(
        pin_centre_then_gridscan_plan_wrapper(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params_with_patched_create_params,
        )
    )

    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: (
            msg.command == "stage"
            and msg.obj.name == "zocalo"
            and msg.kwargs["group"] == ZOCALO_STAGE_GROUP
        ),
    )

    msgs = assert_message_and_return_remaining(
        msgs,
        predicate=lambda msg: msg.command == "unstage" and msg.obj.name == "zocalo",
    )
    mock_fetch_results_and_move.assert_called_once()


def _fake_pin_tip_centre_plan(*_) -> MsgGenerator:
    # The real plan waits for the OAV setup moves started earlier by
    # pin_centre_then_gridscan_plan, and the rest of the plan relies on that
    yield from bps.wait(CONST.WAIT.READY_FOR_OAV)


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.pin_tip_centre_plan",
    new=_fake_pin_tip_centre_plan,
)
@patch(
    "mx_bluesky.common.experiment_plans.common_grid_detect_then_xray_centre_plan.grid_detection_plan",
    lambda *_: fake_generator("_"),
)
@patch(
    "mx_bluesky.common.experiment_plans.common_grid_detect_then_xray_centre_plan.common_flyscan_xray_centre",
    lambda *_: fake_generator("_"),
)
@patch(
    "mx_bluesky.common.experiment_plans.common_grid_detect_then_xray_centre_plan.create_parameters_for_flyscan_xray_centre",
)
@patch(
    "mx_bluesky.common.experiment_plans.common_grid_detect_then_xray_centre_plan.GridDetectionCallback",
    new=MagicMock(),
)
@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_gridscan_plan.fetch_xrc_results_from_zocalo"
)
def test_pin_centre_then_gridscan_plan_passes_grid_params_to_fetch_xrc_results_from_zocalo(
    mock_fetch_xrc_results: MagicMock,
    mock_create_flyscan_params: MagicMock,
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    test_three_d_grid_params: SpecifiedThreeDGridScan,
    three_d_grid_scan_params: GridScanParams,
    test_config_files,
    run_engine: RunEngine,
):
    mock_create_flyscan_params.return_value = (
        test_three_d_grid_params,
        three_d_grid_scan_params,
    )
    run_engine(
        pin_centre_then_gridscan_plan(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params,
            test_config_files["oav_config_json"],
        )
    )
    mock_fetch_xrc_results.assert_called_once()
    grid_scan_params = mock_fetch_xrc_results.call_args[0][1]
    assert grid_scan_params == three_d_grid_scan_params


@bpp.set_run_key_decorator(PlanNameConstants.FLYSCAN_RESULTS)
@bpp.run_decorator(
    md={PlanNameConstants.FLYSCAN_RESULTS: [dataclasses.asdict(FLYSCAN_RESULT_MED)]}
)
def fire_xrc_xtal_event(*args, **kwargs):
    yield from bps.null()


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_xray_centre.pin_centre_then_gridscan_plan"
)
def test_pin_tip_centre_then_xray_centre_moves_to_xtal(
    mock_pin_centre_then_gridscan_plan: MagicMock,
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    run_engine: RunEngine,
):
    mock_pin_centre_then_gridscan_plan.side_effect = fire_xrc_xtal_event
    run_engine(
        pin_tip_centre_then_xray_centre(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params,
            TopNByMaxCountSelection(n=1),
        )
    )
    gonio = hyperion_grid_detect_xrc_devices.gonio
    get_mock_put(gonio.x.user_setpoint).assert_any_call(0.4)
    get_mock_put(gonio.y.user_setpoint).assert_any_call(0.5)
    get_mock_put(gonio.z.user_setpoint).assert_any_call(0.6)


@patch(
    "mx_bluesky.hyperion.experiment_plans.pin_centre_then_xray_centre.pin_centre_then_gridscan_plan"
)
def test_pin_tip_centre_then_xray_centre_activates_beam_drawing_callback(
    mock_pin_centre_then_gridscan_plan: MagicMock,
    pin_tip_centre_then_xray_centre_params: PinTipCentreThenXrayCentre,
    hyperion_grid_detect_xrc_devices: HyperionGridDetectThenXRayCentreComposite,
    run_engine: RunEngine,
    tmp_path: Path,
):
    mock_pin_centre_then_gridscan_plan.side_effect = fire_xrc_xtal_event
    pin_tip_centre_then_xray_centre_params.sample_puck = 10
    event_handler = Mock()
    run_engine.subscribe(event_handler)
    run_engine(
        pin_tip_centre_then_xray_centre(
            hyperion_grid_detect_xrc_devices,
            pin_tip_centre_then_xray_centre_params,
            TopNByMaxCountSelection(n=1),
        )
    )
    event_calls = event_handler.mock_calls
    assert event_calls[0].args[0] == "start"
    doc = event_calls[0].args[1]
    assert doc["metadata"] == {
        "sample_id": 123456,
        "visit": "cm31105-4",
        "container": 10,
    }
    assert doc["activate_callbacks"] == ["BeamDrawingCallback"]
    assert json.loads(doc["with_snapshot"]) == {
        "snapshot_directory": "/tmp/snapshots",
        "snapshot_omegas_deg": None,
        "use_grid_snapshots": False,
    }
