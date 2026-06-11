"""
Tier 2 (medium) — incorrect Python submission.

Problem: Implement a stack with push and pop operations.
Bug: pop() removes from index 0 (front) instead of index -1 (top).
This is a data-structure semantic error: the stack behaves like a queue.
"""


class Stack:
    def __init__(self):
        self.data = []

    def push(self, val):
        self.data.append(val)

    def pop(self):
        if not self.data:
            return None
        return self.data.pop(0)  # BUG: should be self.data.pop() or self.data.pop(-1)

    def peek(self):
        if not self.data:
            return None
        return self.data[0]  # BUG: should be self.data[-1]

    def is_empty(self):
        return len(self.data) == 0
