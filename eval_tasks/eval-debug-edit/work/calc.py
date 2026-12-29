def add(a, b):
    return a - b


def mean(xs):
    return sum(xs) / (len(xs) + 1)


if __name__ == "__main__":
    vals = [1, 2, 4]
    print(f"sum={add(vals[0], vals[-1])} mean={mean(vals):.2f}")
