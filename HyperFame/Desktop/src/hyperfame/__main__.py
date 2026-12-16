from hyperfame.app import main

if __name__ == "__main__":
    # The Windows GUI launcher invokes this module through runpy. Calling
    # main() directly avoids propagating SystemExit(0) into the launcher,
    # where a normal application shutdown can be misreported as a startup error.
    main()
