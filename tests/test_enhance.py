import pytest

np = pytest.importorskip("numpy")  # CI 不装 numpy / OpenCV
cv2 = pytest.importorskip("cv2")

from search_car.enhance import FrameEnhancer, mannequin_114_input, wiener_deblur  # noqa: E402


def test_disabled_enhancement_preserves_pixels():
    frame = np.random.default_rng(1).integers(0, 256, (32, 48, 3), dtype=np.uint8)
    assert np.array_equal(FrameEnhancer(0, 0).apply(frame), frame)


def test_mannequin_114_geometry_and_flat_region_brightness():
    frame = np.full((240, 320, 3), 0, dtype=np.uint8)
    actual = mannequin_114_input(frame)
    expected = np.full((226, 328, 3), 114, dtype=np.uint8)
    expected[35:191, 60:268] = 128
    np.testing.assert_array_equal(actual, expected)


def test_wiener_preserves_constant_brightness():
    image = np.full((64, 80), 127, dtype=np.uint8)
    assert np.array_equal(wiener_deblur(image, 2, 0.01), image)


def test_wiener_gaussian_restoration_and_alignment():
    sharp = np.full((96, 96), 40, dtype=np.uint8)
    sharp[30:66, 38:58] = 200
    blurred = cv2.GaussianBlur(sharp, (13, 13), 2)
    restored = wiener_deblur(blurred, 2, 0.01)
    error_before = np.mean((blurred.astype(float) - sharp) ** 2)
    error_after = np.mean((restored.astype(float) - sharp) ** 2)
    assert error_after < error_before
    assert restored.shape == sharp.shape and restored.dtype == sharp.dtype
    assert np.allclose(restored, restored[::-1, ::-1], atol=1)


@pytest.mark.parametrize("sigma,k", [(0, 0.01), (11, 0.01), (1, 0), (1, 1.1)])
def test_wiener_rejects_invalid_parameters(sigma, k):
    with pytest.raises(ValueError):
        wiener_deblur(np.zeros((32, 32), dtype=np.uint8), sigma, k)
