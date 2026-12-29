def is_prime(n):
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    i = 3
    while i * i <= n:
        if n % i == 0:
            return False
        i += 2
    return True


primes = []
n = 2
while len(primes) < 5:
    if is_prime(n):
        primes.append(n)
    n += 1

for p in primes:
    print(p)