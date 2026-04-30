"""Cost-aware inference cascade package for rental fraud image detection."""

__all__ = ["ErrorRiskCalibrator", "LocalFraudDetector", "fit_calibrator"]


def __getattr__(name: str):
    if name == "ErrorRiskCalibrator":
        from .calibration import ErrorRiskCalibrator

        return ErrorRiskCalibrator
    if name == "fit_calibrator":
        from .calibration import fit_calibrator

        return fit_calibrator
    if name == "LocalFraudDetector":
        from .modeling import LocalFraudDetector

        return LocalFraudDetector
    raise AttributeError(name)
