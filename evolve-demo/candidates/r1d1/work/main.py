def is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    d = 3
    while d * d <= n:
        if n % d == 0:
            return False
        d += 2
    return True


primes = []
n = 2
while len(primes) < 5:
    if is_prime(n):
        primes.append(n)
    n += 1

for p in primes:
    print(p)