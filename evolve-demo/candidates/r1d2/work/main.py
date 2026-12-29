primes = 0
n = 2
while primes < 5:
    if all(n % d for d in range(2, int(n**0.5) + 1)):
        print(n)
        primes += 1
    n += 1
