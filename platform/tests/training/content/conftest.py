import pytest
from rest_framework.test import APIClient


@pytest.fixture
def reader(learner):
    made = APIClient(REMOTE_ADDR="203.0.113.8")
    made.force_authenticate(learner)
    return made
