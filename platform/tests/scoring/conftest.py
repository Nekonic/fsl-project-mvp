import pytest

from tests.scoring import targets


@pytest.fixture
def w1_target():
    return targets.w1_target()


@pytest.fixture
def w2_target():
    return targets.w2_target()
