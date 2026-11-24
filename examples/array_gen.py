import random
import sys

seed, size = map(int, sys.argv[1:])
rng = random.Random(seed)
n = rng.randint(1, min(size, 200000))
a = [rng.randint(-10, 10) for _ in range(n)]
left = rng.randrange(n)
right = rng.randrange(left, n)
k = sum(a[left:right+1]) if seed % 2 else rng.randrange(-20, 21)
print(n, k)
print(*a)

