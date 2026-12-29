"""The code to speed up: how many pairs of numbers add up to the target?"""


def count_pairs(numbers, target):
    found = 0
    for i in range(len(numbers)):
        for j in range(i):
            if numbers[i] + numbers[j] == target:
                found += 1
    return found
