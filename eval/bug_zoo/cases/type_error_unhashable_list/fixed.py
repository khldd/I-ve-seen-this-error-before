"""Using a list as a dictionary key."""


def index_by_position(points):
    index = {}
    for point in points:
        index[tuple(point)] = True
    return index


def main():
    print(index_by_position([[0, 1], [2, 3]]))


main()
