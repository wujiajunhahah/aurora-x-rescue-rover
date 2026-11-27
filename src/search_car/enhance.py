"""Contrast and edge enhancement for BGR frames from the car camera."""

import cv2
import numpy as np


def mannequin_114_input(frame):
    """Build the locally normalized, padded detector input validated on clip 114."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mean = cv2.GaussianBlur(gray, (0, 0), sigmaX=10)
    mean_square = cv2.GaussianBlur(gray * gray, (0, 0), sigmaX=10)
    std = np.sqrt(np.maximum(0, mean_square - mean * mean))
    normalized = np.clip(128 + (gray - mean) * 30 / (std + 3), 0, 255).astype(np.uint8)
    bgr = cv2.cvtColor(normalized, cv2.COLOR_GRAY2BGR)
    height, width = gray.shape
    size = (round(width * 0.65), round(height * 0.65))
    small = cv2.resize(bgr, size, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(small, 35, 35, 60, 60, cv2.BORDER_CONSTANT, value=(114, 114, 114))


def wiener_deblur(luma, sigma, regularization):
    """Try a Gaussian PSF; its match to the physical film still needs validation."""
    if not 0 < sigma <= 10 or not 0 < regularization <= 1:
        raise ValueError("去模糊 sigma 应在 (0, 10]，K 应在 (0, 1]")
    radius = max(1, int(np.ceil(3 * sigma)))
    padded = cv2.copyMakeBorder(luma, radius, radius, radius, radius, cv2.BORDER_REFLECT)
    kernel = cv2.getGaussianKernel(2 * radius + 1, sigma)
    psf = np.zeros(padded.shape, dtype=np.float64)
    psf[:len(kernel), :len(kernel)] = kernel @ kernel.T
    psf = np.roll(psf, (-radius, -radius), axis=(0, 1))
    transfer = np.fft.rfft2(psf)
    # Normalize DC gain to preserve a constant image's brightness.
    inverse = (1 + regularization) * transfer.conj() / (
        np.abs(transfer) ** 2 + regularization
    )
    restored = np.fft.irfft2(np.fft.rfft2(padded) * inverse, s=padded.shape, axes=(0, 1))
    cropped = restored[radius:-radius, radius:-radius]
    return np.clip(np.rint(cropped), 0, 255).astype(np.uint8)


class FrameEnhancer:
    def __init__(self, clip_limit=2.0, sharpen_gain=0.5, deblur_sigma=0, wiener_k=0.01):
        self.clahe = (
            cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8))
            if clip_limit > 0 else None
        )
        self.sharpen_gain = sharpen_gain
        self.deblur_sigma = deblur_sigma
        self.wiener_k = wiener_k

    def apply(self, frame):
        if self.clahe is None and self.sharpen_gain == 0 and self.deblur_sigma == 0:
            return frame.copy()
        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        luma = ycrcb[:, :, 0]
        if self.deblur_sigma > 0:
            luma = wiener_deblur(luma, self.deblur_sigma, self.wiener_k)
        if self.clahe is not None:
            luma = self.clahe.apply(luma)
        blurred = cv2.GaussianBlur(luma, (0, 0), sigmaX=1.0)
        ycrcb[:, :, 0] = cv2.addWeighted(
            luma, 1 + self.sharpen_gain, blurred, -self.sharpen_gain, 0
        )
        return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)
