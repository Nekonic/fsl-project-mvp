from django.contrib.auth.hashers import PBKDF2PasswordHasher

OWASP_PBKDF2_SHA256_ITERATIONS = 600_000


class Pbkdf2AtOwaspIterations(PBKDF2PasswordHasher):
    iterations = OWASP_PBKDF2_SHA256_ITERATIONS
