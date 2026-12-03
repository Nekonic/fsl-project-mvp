import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)


class SlowRequests:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        began = time.monotonic()
        answer = self.get_response(request)
        took = time.monotonic() - began
        if took >= settings.SLOW_REQUEST_SECONDS:
            logger.info("%s %s answered %s after %.2f s", request.method, request.path, answer.status_code, took)
        return answer
