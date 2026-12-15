from functools import partial
from unittest.mock import AsyncMock, MagicMock, call, patch

import numpy as np
import pytest
from bluesky import plan_stubs as bps
from bluesky.plan_stubs import null
from bluesky.run_engine import RunEngine, RunEngineResult
from bluesky.utils import FailedStatus
from dodal.devices.oav.oav_detector import OAV
from dodal.devices.oav.pin_image_recognition import PinTipDetection
from dodal.devices.oav.pin_image_recognition.utils import SampleLocation
from dodal.devices.oav.utils import PinNotFoundError
from dodal.devices.smargon import Smargon
from ophyd_async.core import (
    completed_status,
    get_mock_put,
    set_mock_attr,
    set_mock_value,
)
from ophyd_async.epics.motor import MotorLimitsError

from mx_bluesky.common.device_setup_plans.gonio import (
    move_gonio_warn_on_out_of_range,
)
from mx_bluesky.common.experiment_plans.pin_tip_centring_plan import (
    DEFAULT_STEP_SIZE,
    PinTipCentringComposite,
    move_pin_into_view,
    pin_tip_centre_plan,
    trigger_and_return_pin_tip,
)
from mx_bluesky.common.utils.exceptions import (
    SampleError,
    WarningError,
)


def get_fake_pin_values_generator(x, y):
    yield from null()
    return np.array([x, y])


FAKE_EDGE_ARRAYS = np.array([1.0, 2.0, 3.0]), np.array([3.0, 4.0, 5.0])


@pytest.fixture
def mock_pin_tip(pin_tip: PinTipDetection):
    pin_tip._get_tip_and_edge_data = AsyncMock(return_value=pin_tip.INVALID_POSITION)
    return pin_tip


@pytest.fixture
def smargon_with_limits(smargon: Smargon) -> Smargon:
    set_mock_value(smargon.x.high_limit_travel, 2)
    set_mock_value(smargon.x.low_limit_travel, -2)
    set_mock_value(smargon.y.high_limit_travel, 2)
    set_mock_value(smargon.y.low_limit_travel, -2)
    set_mock_value(smargon.z.high_limit_travel, 2)
    set_mock_value(smargon.z.low_limit_travel, -2)
    return smargon


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_given_the_pin_tip_is_already_in_view_when_get_tip_into_view_then_tip_returned_and_smargon_not_moved(
    smargon_with_limits: Smargon, run_engine: RunEngine, mock_pin_tip: PinTipDetection
):
    set_mock_value(mock_pin_tip.triggered_tip, np.array([100, 200]))

    set_mock_attr(
        mock_pin_tip, "trigger", MagicMock(side_effect=lambda: completed_status())
    )

    result = run_engine(move_pin_into_view(mock_pin_tip, smargon_with_limits))

    mock_pin_tip.trigger.assert_called_once()  # type: ignore
    assert await smargon_with_limits.x.user_setpoint.get_value() == 0
    assert isinstance(result, RunEngineResult)
    assert result.plan_result == (100, 200)
    assert all(type(_) is int for _ in result.plan_result)


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_given_no_tip_found_but_will_be_found_when_get_tip_into_view_then_smargon_moved_positive_and_tip_returned(
    smargon_with_limits: Smargon, run_engine: RunEngine, mock_pin_tip: PinTipDetection
):
    set_mock_value(mock_pin_tip.validity_timeout, 0.015)

    async def set_pin_tip_when_x_moved(f, *args, **kwargs):
        mock_pin_tip._get_tip_and_edge_data.return_value = SampleLocation(  # type: ignore
            100, 200, *FAKE_EDGE_ARRAYS
        )
        return await f(*args, **kwargs)

    x_user_setpoint = get_mock_put(smargon_with_limits.x.user_setpoint)
    x_user_setpoint.side_effect = partial(
        set_pin_tip_when_x_moved, x_user_setpoint.side_effect
    )

    result = run_engine(move_pin_into_view(mock_pin_tip, smargon_with_limits))

    assert await smargon_with_limits.x.user_setpoint.get_value() == DEFAULT_STEP_SIZE
    assert isinstance(result, RunEngineResult)
    assert result.plan_result == (100, 200)


@pytest.mark.parametrize(
    "expected_step_size, returned_location",
    [[DEFAULT_STEP_SIZE, (None, None)], [-DEFAULT_STEP_SIZE, (0, 100)]],
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_tip_found_only_after_all_iterations_exhausted_in_the_same_direction_then_tip_returned(
    smargon_with_limits: Smargon,
    run_engine: RunEngine,
    mock_pin_tip: PinTipDetection,
    expected_step_size: float,
    returned_location: tuple[int, int],
):
    set_mock_value(mock_pin_tip.validity_timeout, 0.015)
    mock_pin_tip._get_tip_and_edge_data.return_value = SampleLocation(  # type: ignore
        returned_location[0], returned_location[1], *FAKE_EDGE_ARRAYS
    )

    iterations = 0

    async def set_pin_tip_when_x_moved(f, *args, **kwargs):
        nonlocal iterations
        iterations += 1
        location = returned_location
        if iterations == 2:
            location = (100, 200)

        mock_pin_tip._get_tip_and_edge_data.return_value = SampleLocation(  # type: ignore
            location[0], location[1], *FAKE_EDGE_ARRAYS
        )

        return await f(*args, **kwargs)

    x_user_setpoint = get_mock_put(smargon_with_limits.x.user_setpoint)
    x_user_setpoint.side_effect = partial(
        set_pin_tip_when_x_moved, x_user_setpoint.side_effect
    )

    result = run_engine(
        move_pin_into_view(mock_pin_tip, smargon_with_limits, max_steps=2)
    )

    x_user_setpoint.assert_has_calls(
        [call(expected_step_size), call(expected_step_size * 2)]
    )
    assert isinstance(result, RunEngineResult)
    assert result.plan_result == (100, 200)
    assert all(type(_) is int for _ in result.plan_result)


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_given_tip_at_zero_but_will_be_found_when_get_tip_into_view_then_smargon_moved_negative_and_tip_returned(
    smargon_with_limits: Smargon, run_engine: RunEngine, mock_pin_tip: PinTipDetection
):
    mock_pin_tip._get_tip_and_edge_data.return_value = SampleLocation(  # type: ignore
        0, 100, *FAKE_EDGE_ARRAYS
    )
    set_mock_value(mock_pin_tip.validity_timeout, 0.15)

    async def set_pin_tip_when_x_moved(f, *args, **kwargs):
        mock_pin_tip._get_tip_and_edge_data.return_value = SampleLocation(  # type: ignore
            100, 200, *FAKE_EDGE_ARRAYS
        )
        return await f(*args, **kwargs)

    x_user_setpoint = get_mock_put(smargon_with_limits.x.user_setpoint)
    x_user_setpoint.side_effect = partial(
        set_pin_tip_when_x_moved, x_user_setpoint.side_effect
    )

    result = run_engine(move_pin_into_view(mock_pin_tip, smargon_with_limits))

    assert await smargon_with_limits.x.user_setpoint.get_value() == -DEFAULT_STEP_SIZE
    assert result.plan_result == (100, 200)  # type: ignore


def test_trigger_and_return_pin_tip_works_for_ophyd_pin_tip_detection(
    ophyd_pin_tip_detection: PinTipDetection, run_engine: RunEngine
):
    mock_trigger_result = SampleLocation(100, 200, np.array([]), np.array([]))
    ophyd_pin_tip_detection._get_tip_and_edge_data = AsyncMock(
        return_value=mock_trigger_result
    )
    re_result = run_engine(trigger_and_return_pin_tip(ophyd_pin_tip_detection))
    assert all(re_result.plan_result == (100, 200))  # type: ignore


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.trigger_and_return_pin_tip"
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_pin_tip_starting_near_negative_edge_doesnt_exceed_limit(
    mock_trigger_and_return_tip: MagicMock,
    smargon_with_limits: Smargon,
    oav: OAV,
    run_engine: RunEngine,
    pin_tip: PinTipDetection,
):
    mock_trigger_and_return_tip.side_effect = [
        get_fake_pin_values_generator(0, 100),
        get_fake_pin_values_generator(0, 100),
    ]

    set_mock_value(smargon_with_limits.x.user_setpoint, -1.8)
    set_mock_value(smargon_with_limits.x.user_readback, -1.8)

    with pytest.raises(WarningError):
        run_engine(move_pin_into_view(pin_tip, smargon_with_limits, max_steps=1))

    assert await smargon_with_limits.x.user_setpoint.get_value() == -2


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.trigger_and_return_pin_tip"
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_pin_tip_starting_near_positive_edge_doesnt_exceed_limit(
    mock_trigger_and_return_pin_tip: MagicMock,
    smargon_with_limits: Smargon,
    run_engine: RunEngine,
    pin_tip: PinTipDetection,
):
    mock_trigger_and_return_pin_tip.side_effect = [
        get_fake_pin_values_generator(
            PinTipDetection.INVALID_POSITION[0], PinTipDetection.INVALID_POSITION[1]
        ),
        get_fake_pin_values_generator(
            PinTipDetection.INVALID_POSITION[0], PinTipDetection.INVALID_POSITION[1]
        ),
    ]
    set_mock_value(smargon_with_limits.x.user_setpoint, 1.8)
    set_mock_value(smargon_with_limits.x.user_readback, 1.8)

    with pytest.raises(WarningError):
        run_engine(move_pin_into_view(pin_tip, smargon_with_limits, max_steps=1))

    assert await smargon_with_limits.x.user_setpoint.get_value() == 2


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    new=MagicMock(),
)
async def test_given_no_tip_found_ever_when_get_tip_into_view_then_smargon_moved_positive_and_exception_thrown(
    smargon_with_limits: Smargon, run_engine: RunEngine, pin_tip: PinTipDetection
):
    set_mock_value(pin_tip.triggered_tip, pin_tip.INVALID_POSITION)
    set_mock_value(pin_tip.validity_timeout, 0.01)

    with pytest.raises(WarningError):
        run_engine(move_pin_into_view(pin_tip, smargon_with_limits))

    assert await smargon_with_limits.x.user_setpoint.get_value() == 1


@pytest.mark.parametrize(
    "x_high, x_low, y_high, y_low, z_high, z_low, test_x, test_y, test_z",
    [
        (99, -99, 99, -99, 99, -99, 100, 0, 0),
        (99, -99, 99, -99, 99, -99, -100, 0, 0),
        (99, -99, 99, -99, 99, -99, 0, 100, 0),
        (99, -99, 99, -99, 99, -99, 0, -100, 0),
        (99, -99, 99, -99, 99, -99, 0, 0, 100),
        (99, -99, 99, -99, 99, -99, 0, 0, -100),
    ],
)
def test_given_moving_out_of_range_when_move_with_warn_called_then_warning_exception(
    run_engine: RunEngine,
    smargon: Smargon,
    x_high,
    x_low,
    y_high,
    y_low,
    z_high,
    z_low,
    test_x,
    test_y,
    test_z,
):
    set_mock_value(smargon.x.dial_high_limit_travel, x_high)
    set_mock_value(smargon.x.dial_low_limit_travel, x_low)
    set_mock_value(smargon.x.high_limit_travel, x_high)
    set_mock_value(smargon.x.low_limit_travel, x_low)
    set_mock_value(smargon.y.dial_high_limit_travel, y_high)
    set_mock_value(smargon.y.dial_low_limit_travel, y_low)
    set_mock_value(smargon.y.high_limit_travel, y_high)
    set_mock_value(smargon.y.low_limit_travel, y_low)
    set_mock_value(smargon.z.dial_high_limit_travel, z_high)
    set_mock_value(smargon.z.dial_low_limit_travel, z_low)
    set_mock_value(smargon.z.high_limit_travel, z_high)
    set_mock_value(smargon.z.low_limit_travel, z_low)

    with pytest.raises(WarningError):
        run_engine(move_gonio_warn_on_out_of_range(smargon, (test_x, test_y, test_z)))


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.mv",
    new=MagicMock(side_effect=FailedStatus(RuntimeError("RuntimeError"))),
)
def test_re_raise_failed_status_that_is_not_motor_limits_exception(
    run_engine: RunEngine, smargon: Smargon
):
    with pytest.raises(FailedStatus) as fs:
        run_engine(move_gonio_warn_on_out_of_range(smargon, (0, 0, 0)))

    assert fs.type is FailedStatus
    assert not isinstance(fs.value.args[0], MotorLimitsError)
    assert isinstance(fs.value.args[0], RuntimeError)


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.mv",
    new=MagicMock(side_effect=RuntimeError("RuntimeError")),
)
def test_does_not_catch_exception_that_is_not_motor_limits_exception(
    run_engine: RunEngine, smargon: Smargon
):
    with pytest.raises(RuntimeError, match="RuntimeError"):
        run_engine(move_gonio_warn_on_out_of_range(smargon, (0, 0, 0)))


def return_pixel(pixel, *args):
    yield from null()
    return pixel


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.wait_for_tip_to_be_found",
    new=partial(return_pixel, (200, 200)),
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.get_move_required_so_that_beam_is_at_pixel",
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.move_pin_into_view",
    new=partial(return_pixel, (100, 100)),
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.pre_centring_setup_oav",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    autospec=True,
)
async def test_when_pin_tip_centre_plan_called_then_expected_plans_called(
    mock_sleep,
    mock_setup_oav,
    get_move: MagicMock,
    smargon: Smargon,
    oav: OAV,
    test_config_files: dict[str, str],
    run_engine: RunEngine,
):
    def mock_get_move_plan(gonio, pixel, oav):
        """Mock bluesky plan"""
        if False:
            yield from bps.null()
        return np.array([1.0, 2.0, 3.0])

    get_move.side_effect = mock_get_move_plan

    set_mock_value(oav.zoom_controller.level, "1.0")
    composite = PinTipCentringComposite(
        oav=oav,
        gonio=smargon,
        pin_tip_detection=MagicMock(spec=PinTipDetection),
    )
    run_engine(pin_tip_centre_plan(composite, 50, test_config_files["oav_config_json"]))

    assert mock_setup_oav.call_count == 1

    assert len(get_move.call_args_list) == 2

    args, _ = get_move.call_args_list[0]
    assert args[1] == (117, 100)

    assert await smargon.omega.user_setpoint.get_value() == -90

    args, _ = get_move.call_args_list[1]
    assert args[1] == (217, 200)


@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.wait_for_tip_to_be_found",
    new=partial(return_pixel, (200, 200)),
)
@patch(
    "dodal.devices.oav.utils.get_move_required_so_that_beam_is_at_pixel",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.move_pin_into_view",
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.pre_centring_setup_oav",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    autospec=True,
)
def test_given_pin_tip_detect_using_ophyd_when_pin_tip_centre_plan_called_then_expected_plans_called(
    mock_sleep,
    mock_setup_oav,
    mock_move_into_view,
    get_move: MagicMock,
    smargon: Smargon,
    oav: OAV,
    test_config_files: dict[str, str],
    run_engine: RunEngine,
):
    set_mock_value(smargon.omega.user_readback, 0)  # type: ignore
    mock_ophyd_pin_tip_detection = MagicMock(spec=PinTipDetection)
    composite = PinTipCentringComposite(
        oav=oav,
        gonio=smargon,
        pin_tip_detection=mock_ophyd_pin_tip_detection,
    )
    mock_move_into_view.side_effect = partial(return_pixel, (100, 100))
    run_engine(pin_tip_centre_plan(composite, 50, test_config_files["oav_config_json"]))

    mock_move_into_view.assert_called_once_with(mock_ophyd_pin_tip_detection, smargon)

    assert mock_setup_oav.call_count == 1


@patch(
    "dodal.devices.oav.utils.get_move_required_so_that_beam_is_at_pixel",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.move_pin_into_view",
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.pre_centring_setup_oav",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.bps.sleep",
    autospec=True,
)
@patch(
    "mx_bluesky.common.experiment_plans.pin_tip_centring_plan.wait_for_tip_to_be_found",
    autospec=True,
)
def test_warning_raised_if_pin_tip_goes_out_of_view_after_rotation(
    mock_wait_for_tip,
    mock_sleep,
    mock_setup_oav,
    mock_move_into_view,
    get_move: MagicMock,
    smargon: Smargon,
    oav: OAV,
    test_config_files: dict[str, str],
    run_engine: RunEngine,
):
    set_mock_value(smargon.omega.user_readback, 0)  # type: ignore
    mock_ophyd_pin_tip_detection = MagicMock(spec=PinTipDetection)
    composite = PinTipCentringComposite(
        oav=oav,
        gonio=smargon,
        pin_tip_detection=mock_ophyd_pin_tip_detection,
    )

    def raise_exception(*args):
        yield from bps.null()
        raise PinNotFoundError()

    mock_wait_for_tip.side_effect = raise_exception
    mock_move_into_view.side_effect = partial(return_pixel, (100, 100))
    with pytest.raises(SampleError):
        run_engine(
            pin_tip_centre_plan(composite, 50, test_config_files["oav_config_json"])
        )
    assert mock_wait_for_tip.call_count == 1
