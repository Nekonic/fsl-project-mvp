from django.contrib.auth.hashers import Argon2PasswordHasher, PBKDF2PasswordHasher

OWASP_ARGON2ID_MEMORY_KIB = 19 * 1024
OWASP_ARGON2ID_ITERATIONS = 2
OWASP_ARGON2ID_PARALLELISM = 1
OWASP_PBKDF2_SHA256_ITERATIONS = 600_000


class Argon2idAtOwaspMinimum(Argon2PasswordHasher):
    memory_cost = OWASP_ARGON2ID_MEMORY_KIB
    time_cost = OWASP_ARGON2ID_ITERATIONS
    parallelism = OWASP_ARGON2ID_PARALLELISM


class Pbkdf2AtOwaspIterations(PBKDF2PasswordHasher):
    iterations = OWASP_PBKDF2_SHA256_ITERATIONS
