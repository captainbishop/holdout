import pytest

from holdout import sandbox, tasks

IMAGE = "python:3.13-slim"


@pytest.fixture(scope="session")
def base_image():
    """Pull the image that some tests run directly. The sandbox never pulls one itself."""
    if not sandbox.has(IMAGE):
        tasks.make(IMAGE, None)
