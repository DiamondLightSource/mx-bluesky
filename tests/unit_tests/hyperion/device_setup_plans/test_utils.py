from unittest.mock import MagicMock

import pytest
from bluesky import plan_stubs as bps
from dodal.beamlines import i03
from ophyd_async.core import set_mock_attr

from mx_bluesky.common.device_setup_plans.utils import (
    start_preparing_data_collection_then_do_plan,
)


@pytest.fixture()
def mock_eiger():
    eiger = i03.eiger.build(mock=True)
    eiger.detector_params = MagicMock()
    eiger.async_stage = MagicMock()
    eiger.disarm_detector = MagicMock()
    return eiger


class MyTestError(Exception):
    pass


def test_given_plan_raises_when_exception_raised_then_eiger_disarmed_and_correct_exception_returned(
    beamstop_phase1, mock_eiger, detector_motion, run_engine
):
    def my_plan():
        yield from bps.null()
        raise MyTestError()

    eiger = mock_eiger

    with pytest.raises(MyTestError):
        run_engine(
            start_preparing_data_collection_then_do_plan(
                beamstop_phase1, eiger, detector_motion, 100, my_plan()
            )
        )

    # Check detector was armed
    eiger.async_stage.assert_called_once()

    eiger.disarm_detector.assert_called_once()


@pytest.fixture()
def null_plan():
    yield from bps.null()


def test_given_shutter_open_fails_then_eiger_disarmed_and_correct_exception_returned(
    beamstop_phase1, mock_eiger, null_plan, run_engine
):
    detector_motion = MagicMock()
    set_mock_attr(detector_motion.z, "set", MagicMock(side_effect=MyTestError))

    with pytest.raises(MyTestError):
        run_engine(
            start_preparing_data_collection_then_do_plan(
                beamstop_phase1, mock_eiger, detector_motion, 100, null_plan
            )
        )

    mock_eiger.async_stage.assert_called_once()
    detector_motion.z.set.assert_called_once()
    mock_eiger.disarm_detector.assert_called_once()


def test_given_detector_move_fails_then_eiger_disarmed_and_correct_exception_returned(
    beamstop_phase1, mock_eiger, detector_motion, null_plan, run_engine
):
    set_mock_attr(detector_motion.shutter, "set", MagicMock(side_effect=MyTestError))
    # Spy on the z move rather than checking its setpoint was written: when the plan
    # fails the RunEngine stops the devices it moved, which may cancel the z move
    # before the setpoint is written.
    set_mock_attr(detector_motion.z, "set", MagicMock(wraps=detector_motion.z.set))

    with pytest.raises(MyTestError):
        run_engine(
            start_preparing_data_collection_then_do_plan(
                beamstop_phase1, mock_eiger, detector_motion, 100, null_plan
            )
        )
    mock_eiger.async_stage.assert_called_once()
    detector_motion.z.set.assert_called_once_with(100)  # type: ignore
    mock_eiger.disarm_detector.assert_called_once()
