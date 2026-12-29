"""Tells the engine how to make an input and how to run the code on it."""


def random_workload(rng, shape):
    return [[rng.randrange(shape["span"]) for _ in range(shape["n"])], shape["span"]]


def small_workload(rng):
    size = rng.choice([rng.randrange(12), rng.randrange(12, 400)])      # tiny and middle sizes
    return random_workload(rng, {"n": size, "span": 9})


def compute(workload):
    from pairs import count_pairs      # inside the function: this file is also loaded outside the sandbox
    numbers, target = workload
    return count_pairs(numbers, target)
