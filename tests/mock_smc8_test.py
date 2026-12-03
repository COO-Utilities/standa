"""
Unit tests for smc8.SmcController.

The libximc Axis is replaced by a MagicMock, so no hardware is required.
Run with:  pytest -m unit
"""
# pylint: disable=protected-access,redefined-outer-name,missing-function-docstring
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from hardware_device_base import HardwareMotionBase

import smc8
from smc8 import SmcController

pytestmark = pytest.mark.unit

MIN_LIMIT = -2000
MAX_LIMIT = 2000


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_axis():
    """A mocked libximc Axis with sensible default return values."""
    axis = MagicMock(name="Axis")
    axis.get_engine_settings.return_value = SimpleNamespace(MicrostepMode=9)
    axis.get_edges_settings.return_value = SimpleNamespace(
        LeftBorder=MIN_LIMIT, RightBorder=MAX_LIMIT)
    axis.get_position.return_value = SimpleNamespace(Position=10)
    axis.get_serial_number.return_value = 12345678
    axis.get_power_settings.return_value = "power"
    axis.get_device_information.return_value = "info"
    axis.get_status.return_value = SimpleNamespace(
        CurPosition=10, Flags=smc8.ximc.StateFlags(0), MvCmdSts=smc8.ximc.MvcmdStatus.MVCMD_STOP)
    return axis


@pytest.fixture
def patched_axis_cls(mock_axis):
    """Patch smc8.ximc.Axis so that constructing it returns mock_axis."""
    with patch("smc8.ximc.Axis", return_value=mock_axis) as axis_cls:
        yield axis_cls


@pytest.fixture
def disconnected():
    """A fresh controller that has not been connected."""
    return SmcController(log=False)


@pytest.fixture
def controller(mock_axis):
    """A controller in the connected state with a mocked axis and limits set."""
    dev = SmcController(log=False)
    dev._axis = mock_axis
    dev.connected = True
    dev.min_limit = MIN_LIMIT
    dev.max_limit = MAX_LIMIT
    return dev


def set_flags(axis, flags):
    axis.get_status.return_value = SimpleNamespace(
        CurPosition=10, Flags=smc8.ximc.StateFlags(flags),
        MvCmdSts=smc8.ximc.MvcmdStatus.MVCMD_STOP)


# ---------------------------------------------------------------------------
# construction
# ---------------------------------------------------------------------------

def test_is_motion_base_subclass():
    assert issubclass(SmcController, HardwareMotionBase)


def test_default_state(disconnected):
    dev = disconnected
    assert dev.connected is False
    assert dev.initialized is False
    assert dev.logger is None
    assert dev.serial_number is None
    assert dev.min_limit is None and dev.max_limit is None
    assert dev._axis is None
    assert dev._uPOSITION == 0


def test_logging_enabled_uses_logfile(tmp_path):
    logfile = str(tmp_path / "smc8_unit_test.log")
    dev = SmcController(log=True, logfile=logfile)
    try:
        assert dev.logger is not None
        dev.report_info("hello")
        for handler in dev.logger.handlers:
            handler.flush()
        with open(logfile, encoding="utf-8") as fh:
            assert "hello" in fh.read()
    finally:
        for handler in list(dev.logger.handlers):
            handler.close()
            dev.logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# connect / disconnect
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("conn_type, prefix", [
    ("serial", "xi-com://"),
    ("tcp", "xi-tcp://"),
    ("xinet", "xi-net://"),
    ("  XiNet ", "xi-net://"),  # case/whitespace insensitive
])
def test_connect_builds_uri(disconnected, patched_axis_cls, mock_axis, conn_type, prefix):
    assert disconnected.connect("host/1234", 0, connection_type=conn_type) is True
    assert disconnected.device_uri == f"{prefix}host/1234"
    patched_axis_cls.assert_called_once_with(f"{prefix}host/1234")
    mock_axis.open_device.assert_called_once()
    assert disconnected.connected is True


def test_connect_sets_calibration_and_limits(disconnected, patched_axis_cls, mock_axis):
    _ = patched_axis_cls
    disconnected.connect("host/1234", 0, step_size=0.01)
    assert disconnected.step_size_coeff == 0.01
    mock_axis.set_calb.assert_called_once_with(0.01, 9)
    assert disconnected.min_limit == MIN_LIMIT
    assert disconnected.max_limit == MAX_LIMIT


def test_connect_unknown_type_fails(disconnected, patched_axis_cls):
    assert disconnected.connect("host", 0, connection_type="bogus") is False
    assert disconnected.connected is False
    patched_axis_cls.assert_not_called()
    assert disconnected.get_status()[0] == -1


@pytest.mark.parametrize("exc", [ConnectionError("down"), RuntimeError("boom")])
def test_connect_open_failure(disconnected, patched_axis_cls, mock_axis, exc):
    _ = patched_axis_cls
    mock_axis.open_device.side_effect = exc
    assert disconnected.connect("host", 0) is False
    assert disconnected.connected is False
    assert str(exc) in disconnected.get_status()[1]


def test_connect_when_already_connected_is_noop(controller, patched_axis_cls):
    assert controller.connect("host", 0) is True
    patched_axis_cls.assert_not_called()


def test_disconnect(controller, mock_axis):
    assert controller.disconnect() is True
    mock_axis.close_device.assert_called_once()
    assert controller.connected is False


def test_disconnect_when_not_connected(disconnected):
    assert disconnected.disconnect() is True


def test_disconnect_failure_keeps_connected(controller, mock_axis):
    mock_axis.close_device.side_effect = RuntimeError("stuck")
    assert controller.disconnect() is False
    assert controller.connected is True


# ---------------------------------------------------------------------------
# methods that require a connection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method, args, expected", [
    ("get_info", (), False),
    ("home", (), False),
    ("set_pos", (10,), False),
    ("move_abs", (10,), False),
    ("move_rel", (10,), False),
    ("get_pos", (), None),
    ("get_attenuation", (), None),
    ("get_axis_status", (), False),
    ("halt", (), False),
    ("get_limits", (), None),
    ("set_attenuation", (10.0,), False),
])
def test_requires_connection(disconnected, method, args, expected):
    assert getattr(disconnected, method)(*args) is expected
    assert disconnected.get_status()[0] == -1


# ---------------------------------------------------------------------------
# get_info
# ---------------------------------------------------------------------------

def test_get_info(controller):
    assert controller.get_info() is True
    assert controller.serial_number == 12345678
    assert controller.power_setting == "power"
    assert controller.device_information == "info"


def test_get_info_failure(controller, mock_axis):
    mock_axis.get_serial_number.side_effect = RuntimeError("no")
    assert controller.get_info() is False


# ---------------------------------------------------------------------------
# limits
# ---------------------------------------------------------------------------

def test_get_limits_not_connected(disconnected):
    """Regression: get_limits before connect must not raise AttributeError."""
    assert disconnected.get_limits() is None
    assert disconnected.min_limit is None and disconnected.max_limit is None


def test_get_limits_axis_error(controller, mock_axis):
    mock_axis.get_edges_settings.side_effect = RuntimeError("no")
    assert controller.get_limits() is None
    assert controller.get_status()[0] == -1


def test_connect_fails_when_limits_unreadable(disconnected, patched_axis_cls, mock_axis):
    _ = patched_axis_cls
    mock_axis.get_edges_settings.side_effect = RuntimeError("no")
    assert disconnected.connect("host", 0) is False
    assert disconnected.connected is False


@pytest.mark.parametrize("failing_call", [
    "get_engine_settings", "set_calb", "get_edges_settings"])
def test_connect_closes_device_on_setup_failure(disconnected, patched_axis_cls,
                                                mock_axis, failing_call):
    """A failure after open_device must close the device again."""
    _ = patched_axis_cls
    getattr(mock_axis, failing_call).side_effect = RuntimeError("setup failed")
    assert disconnected.connect("host", 0) is False
    mock_axis.close_device.assert_called_once()
    assert disconnected.get_status()[0] == -1


def test_connect_does_not_close_if_open_failed(disconnected, patched_axis_cls, mock_axis):
    _ = patched_axis_cls
    mock_axis.open_device.side_effect = RuntimeError("no device")
    assert disconnected.connect("host", 0) is False
    mock_axis.close_device.assert_not_called()


def test_connect_close_error_after_setup_failure(disconnected, patched_axis_cls, mock_axis):
    _ = patched_axis_cls
    mock_axis.get_edges_settings.side_effect = RuntimeError("no")
    mock_axis.close_device.side_effect = RuntimeError("stuck")
    assert disconnected.connect("host", 0) is False
    assert disconnected.connected is False
    assert "stuck" in disconnected.get_status()[1]


def test_connect_success_does_not_close(disconnected, patched_axis_cls, mock_axis):
    _ = patched_axis_cls
    assert disconnected.connect("host", 0) is True
    mock_axis.close_device.assert_not_called()


def test_get_limits(controller, mock_axis):
    mock_axis.get_edges_settings.return_value = SimpleNamespace(LeftBorder=-5, RightBorder=7)
    assert controller.get_limits() == {"1": (-5, 7)}
    assert controller.min_limit == -5
    assert controller.max_limit == 7


# ---------------------------------------------------------------------------
# home / status / halt
# ---------------------------------------------------------------------------

def test_home(controller, mock_axis):
    assert controller.home() is True
    mock_axis.command_homezero.assert_called_once()
    mock_axis.get_status.assert_called()


def test_home_failure(controller, mock_axis):
    mock_axis.command_homezero.side_effect = RuntimeError("jam")
    assert controller.home() is False


def test_get_axis_status_homed(controller, mock_axis):
    set_flags(mock_axis, smc8.ximc.StateFlags.STATE_IS_HOMED)
    status = controller.get_axis_status()
    assert status is mock_axis.get_status.return_value
    assert controller.axstat is status
    assert controller.is_homed() is True


def test_get_axis_status_not_homed(controller, mock_axis):
    set_flags(mock_axis, 0)
    assert controller.get_axis_status() is not False
    assert controller.is_homed() is False


def test_get_axis_status_failure(controller, mock_axis):
    mock_axis.get_status.side_effect = RuntimeError("bus")
    assert controller.get_axis_status() is False


def test_eeprom_connected_but_not_homed(controller, mock_axis):
    """Regression: EEPROM flag alone must not report the stage as homed."""
    set_flags(mock_axis, smc8.ximc.StateFlags.STATE_EEPROM_CONNECTED)
    assert controller.is_homed() is False


def test_eeprom_connected_and_homed(controller, mock_axis):
    """Regression: EEPROM flag must not mask the homed flag."""
    set_flags(mock_axis, smc8.ximc.StateFlags.STATE_EEPROM_CONNECTED
              | smc8.ximc.StateFlags.STATE_IS_HOMED)
    assert controller.is_homed() is True


def test_homed_cleared_when_status_read_fails(controller, mock_axis):
    set_flags(mock_axis, smc8.ximc.StateFlags.STATE_IS_HOMED)
    assert controller.is_homed() is True
    mock_axis.get_status.side_effect = RuntimeError("bus")
    assert controller.is_homed() is False


def test_halt_when_stopped(controller, mock_axis):
    assert controller.halt() is True
    mock_axis.command_stop.assert_called_once()


def test_halt_retries_until_stopped(controller, mock_axis):
    stop = smc8.ximc.MvcmdStatus.MVCMD_STOP
    moving = SimpleNamespace(MvCmdSts=None)
    stopped = SimpleNamespace(MvCmdSts=stop)
    mock_axis.get_status.side_effect = [moving, moving, stopped]
    assert controller.halt() is True
    assert mock_axis.command_stop.call_count == 3


def test_halt_failure(controller, mock_axis):
    mock_axis.command_stop.side_effect = RuntimeError("no")
    assert controller.halt() is False


# ---------------------------------------------------------------------------
# moves
# ---------------------------------------------------------------------------

def test_move_abs(controller, mock_axis):
    assert controller.move_abs(10) is True
    mock_axis.command_move.assert_called_once_with(10, 0)


@pytest.mark.parametrize("pos", [MIN_LIMIT, MAX_LIMIT])
def test_move_abs_at_limits(controller, mock_axis, pos):
    assert controller.move_abs(pos) is True
    mock_axis.command_move.assert_called_once_with(pos, 0)


@pytest.mark.parametrize("pos", [MIN_LIMIT - 1, MAX_LIMIT + 1])
def test_move_abs_out_of_limits(controller, mock_axis, pos):
    assert controller.move_abs(pos) is False
    mock_axis.command_move.assert_not_called()


def test_move_abs_failure(controller, mock_axis):
    mock_axis.command_move.side_effect = RuntimeError("no")
    assert controller.move_abs(10) is False


def test_move_rel(controller, mock_axis):
    assert controller.move_rel(-15) is True
    mock_axis.command_movr.assert_called_once_with(-15, 0)


@pytest.mark.parametrize("delta", [MAX_LIMIT - 10 + 1, MIN_LIMIT - 10 - 1])
def test_move_rel_out_of_limits(controller, mock_axis, delta):
    # current position is 10
    assert controller.move_rel(delta) is False
    mock_axis.command_movr.assert_not_called()


def test_move_rel_position_unavailable(controller, mock_axis):
    """Regression: an unreadable position is reported, not a TypeError."""
    mock_axis.get_position.side_effect = RuntimeError("no")
    assert controller.move_rel(5) is False
    mock_axis.command_movr.assert_not_called()
    assert "position unavailable" in controller.get_status()[1]


def test_set_pos_absolute(controller):
    with patch.object(controller, "move_abs") as move_abs:
        assert controller.set_pos(100) is True
        move_abs.assert_called_once_with(100)


def test_set_pos_relative(controller):
    with patch.object(controller, "move_rel") as move_rel:
        assert controller.set_pos(-5, abs_move=False) is True
        move_rel.assert_called_once_with(-5)


@pytest.mark.parametrize("abs_move, method", [(True, "move_abs"), (False, "move_rel")])
def test_set_pos_propagates_move_failure(controller, abs_move, method):
    """Regression: a rejected move must not be reported as success."""
    with patch.object(controller, method, return_value=False):
        assert controller.set_pos(1, abs_move=abs_move) is False


def test_set_pos_out_of_limits(controller, mock_axis):
    assert controller.set_pos(MAX_LIMIT + 1) is False
    mock_axis.command_move.assert_not_called()


def test_set_pos_failure(controller):
    with patch.object(controller, "move_abs", side_effect=RuntimeError("no")):
        assert controller.set_pos(1) is False


# ---------------------------------------------------------------------------
# position
# ---------------------------------------------------------------------------

def test_get_pos(controller):
    assert controller.get_pos() == 10


def test_get_pos_failure(controller, mock_axis):
    mock_axis.get_position.side_effect = RuntimeError("no")
    assert controller.get_pos() is None


# ---------------------------------------------------------------------------
# attenuation conversions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("atten", [0.5, 1.0, 5.0, 10.0, 20.0, 30.0, 39.0, 40.0])
def test_atten_round_trip(controller, atten):
    pos = controller.atten_to_pos(atten)
    assert isinstance(pos, int)
    assert controller.pos_to_atten(pos) == pytest.approx(atten, abs=0.25)


def test_atten_to_pos_is_monotonic(controller):
    positions = [controller.atten_to_pos(a) for a in range(1, 41)]
    assert positions == sorted(positions, reverse=True)


def test_atten_to_pos_zero_returns_max_limit(controller):
    # the log argument goes non-positive at 0 dB, so the max limit is used
    assert controller.atten_to_pos(0.0) == MAX_LIMIT


def test_pos_to_atten_below_min_limit(controller):
    assert controller.pos_to_atten(MIN_LIMIT - 1) == 40.0


def test_pos_to_atten_above_max_limit(controller):
    assert controller.pos_to_atten(MAX_LIMIT + 1) == 0.0


def test_get_attenuation(controller, mock_axis):
    pos = controller.atten_to_pos(10.0)
    mock_axis.get_position.return_value = SimpleNamespace(Position=pos)
    assert controller.get_attenuation() == pytest.approx(10.0, abs=0.25)


@pytest.mark.parametrize("atten", [None, -0.1, 40.1])
def test_set_attenuation_invalid(controller, atten):
    with patch.object(controller, "set_pos", return_value=True) as set_pos:
        assert controller.set_attenuation(atten) is False
        set_pos.assert_not_called()


@pytest.mark.parametrize("atten", [0.0, 10.0, 40.0])
def test_set_attenuation_in_range(controller, atten):
    with patch.object(controller, "set_pos", return_value=True) as set_pos:
        assert controller.set_attenuation(atten) is True
        set_pos.assert_called_once_with(controller.atten_to_pos(atten))


@pytest.mark.parametrize("min_limit, max_limit", [
    (MIN_LIMIT, MAX_LIMIT),  # in range
    (-500, MAX_LIMIT),       # clamped to min
    (MIN_LIMIT, -1000),      # clamped to max
])
def test_set_attenuation_propagates_move_failure(controller, min_limit, max_limit):
    """Regression: set_attenuation must return False when the move fails."""
    controller.min_limit = min_limit
    controller.max_limit = max_limit
    with patch.object(controller, "set_pos", return_value=False) as set_pos:
        assert controller.set_attenuation(40.0) is False
        set_pos.assert_called_once()


def test_set_attenuation_axis_error(controller, mock_axis):
    mock_axis.command_move.side_effect = RuntimeError("stall")
    assert controller.set_attenuation(10.0) is False


def test_set_attenuation_clamps_to_min_limit(controller):
    controller.min_limit = -500  # 40 dB maps to ~-974, beyond this limit
    with patch.object(controller, "set_pos", return_value=True) as set_pos:
        assert controller.set_attenuation(40.0) is True
        set_pos.assert_called_once_with(-500)


def test_set_attenuation_clamps_to_max_limit(controller):
    controller.max_limit = -600  # 1 dB maps to ~-371, beyond this limit
    with patch.object(controller, "set_pos", return_value=True) as set_pos:
        assert controller.set_attenuation(1.0) is True
        set_pos.assert_called_once_with(-600)


# ---------------------------------------------------------------------------
# get_atomic_value
# ---------------------------------------------------------------------------

def test_get_atomic_value_pos(controller):
    value = controller.get_atomic_value("pos")
    assert value == 10 and isinstance(value, int)


def test_get_atomic_value_atten(controller):
    value = controller.get_atomic_value("atten")
    assert isinstance(value, float)


def test_get_atomic_value_failure(controller, mock_axis):
    mock_axis.get_position.side_effect = RuntimeError("no")
    assert controller.get_atomic_value("pos") is None
    assert controller.get_atomic_value("atten") is None


def test_get_atomic_value_unknown(controller):
    assert controller.get_atomic_value("speed") is None
    assert controller.get_status()[0] == -1


# ---------------------------------------------------------------------------
# misc base-class contract
# ---------------------------------------------------------------------------

def test_initialize(controller):
    assert controller.initialize() is True
    assert controller.initialized is True
    assert controller.serial_number == 12345678


def test_loop_is_always_closed(controller):
    assert controller.close_loop() is True
    assert controller.is_loop_closed() is True


def test_command_reply_not_supported(controller):
    with pytest.raises(NotImplementedError):
        controller._send_command("x")
    with pytest.raises(NotImplementedError):
        controller._read_reply()
