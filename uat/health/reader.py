import json
import sys


def red_evidence(pixel):
    """Positive favors fill, negative favors background, zero is unknown."""
    r, g, b = pixel
    red_excess = r - max(g, b)

    # Near-neutral bright pixels are more likely text than either bar color.
    if min(r, g, b) >= 100 and max(r, g, b) - min(r, g, b) <= 24:
        return 0.0

    # Use red dominance rather than an exact shade. Limit each pixel's vote
    # so a single bright red outlier cannot outweigh a stretch of background.
    threshold = max(12.0, 0.15 * r)
    return max(-1.0, min(1.0, (red_excess - threshold) / 12.0))


def filled_fraction(pixels):
    if not pixels:
        return 0.0

    # Fit one red prefix followed by background. Moving the split one pixel
    # right gains that pixel's evidence. Test both empty and full bars.
    total = best = 0.0
    first = last = 0
    informative = False
    for i, pixel in enumerate(pixels, 1):
        evidence = red_evidence(pixel)
        informative = informative or evidence != 0.0
        total += evidence
        if total > best + 1e-9:
            best = total
            first = last = i
        elif abs(total - best) <= 1e-9:
            last = i

    if not informative:
        return 0.0
    return (first + last) / (2 * len(pixels))


def main():
    json.dump(filled_fraction(json.load(sys.stdin)), sys.stdout)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
