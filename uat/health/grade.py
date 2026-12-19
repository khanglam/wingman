import random


def truth(seed):
    rng = random.Random(seed)
    width = rng.randrange(100, 320)
    return width, rng.randrange(10, width)


def case(seed):
    width, filled = truth(seed)
    rng = random.Random(seed + 1)
    pixels = []
    for i in range(width):
        if i < filled:
            pixels.append(
                [rng.randrange(170, 256), rng.randrange(40, 95), rng.randrange(40, 95)]
            )
        else:
            pixels.append(
                [rng.randrange(15, 42), rng.randrange(15, 42), rng.randrange(15, 42)]
            )
    return pixels


def grade(seed, answer):
    if type(answer) not in (int, float) or not 0 <= answer <= 1:
        return None
    width, filled = truth(seed)
    return -abs(answer - filled / width)
