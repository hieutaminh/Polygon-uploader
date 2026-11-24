n, k = map(int, input().split())
values = list(map(int, input().split()))
answer = 0
for left in range(n):
    total = 0
    for right in range(left, n):
        total += values[right]
        answer += total == k
print(answer)

