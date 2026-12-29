def is_prime(n):
    if n < 2:
        return False
    for d in range(2, int(n ** 0.5) + 1):
        if n % d == 0:
            return False
    return True

n = 0
count = 0
while count < 5:
    n += 1
    if is_prime(n):
        print(n)
        count += 1