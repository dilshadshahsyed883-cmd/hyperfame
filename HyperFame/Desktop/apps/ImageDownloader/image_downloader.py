# -*- coding: utf-8 -*-
# author: Yabin Zheng
# Email: sczhengyabin@hotmail.com

from __future__ import print_function

import argparse
import sys

import crawler
import downloader
import utils

def main(argv):
    parser = argparse.ArgumentParser(description="Image Downloader")
    parser.add_argument("keywords", type=str,
                        help='Keywords to search. ("in quotes")')
    parser.add_argument("--engine", "-e", type=str, default="Google",
                        help="Image search engine.", choices=["Google", "Bing", "Baidu"])
    parser.add_argument("--driver", "-d", type=str, default="chrome_headless",
                        help="Image search engine.", choices=["chrome_headless", "chrome", "api"])
    parser.add_argument("--max-number", "-n", type=int, default=100,
                        help="Max number of images download for the keywords.")
    parser.add_argument("--num-threads", "-j", type=int, default=4,
                        help="Number of threads to concurrently download images.")
    parser.add_argument("--timeout", "-t", type=int, default=10,
                        help="Seconds to timeout when download an image.")
    parser.add_argument("--output", "-o", type=str, default="./download_images",
                        help="Output directory to save downloaded images.")
    parser.add_argument("--safe-mode", "-S", action="store_true", default=False,
                        help="Turn on safe search mode. (Only effective in Google)")
    parser.add_argument("--face-only", "-F", action="store_true", default=False,
                        help="Only search for ")
    parser.add_argument("--proxy_http", "-ph", type=str, default=None,
                        help="Set http proxy (e.g. 192.168.0.2:8080)")
    parser.add_argument("--proxy_socks5", "-ps", type=str, default=None,
                        help="Set socks5 proxy (e.g. 192.168.0.2:1080)")
    # type is not supported for Baidu
    parser.add_argument("--type", "-ty", type=str, default=None,
                        help="What kinds of images to download.", choices=["clipart", "linedrawing", "photograph"])
    # Bing: color for colored images, bw for black&white images, other color contains Red, orange, yellow, green
    # Teal, Blue, Purple, Pink, Brown, Black, Gray, White
    # Baidu: white, bw, black, pink, blue, red, yellow, purple, green, teal, orange, brown
    # Google: bw, red, orange, yellow, green, teal, blue, purple, pink, white, gray, black, brown
    parser.add_argument("--color", "-cl", type=str, default=None,
                        help="Specify the color of desired images.") 

    parser.add_argument('--finish-images', action='store_true', help='Convert WebP and export 16:9 images to Desktop/Clips')
    args = parser.parse_args(args=argv)

    proxy_type = None
    proxy = None
    if args.proxy_http is not None:
        proxy_type = "http"
        proxy = args.proxy_http
    elif args.proxy_socks5 is not None:
        proxy_type = "socks5"
        proxy = args.proxy_socks5

    if not utils.resolve_dependencies(args.driver):
        print("Dependencies not resolved, exit.")
        return

    target = args.max_number if args.max_number > 0 else 10000
    print(f"Requested successful images: {target}")
    saved_paths = []
    successes = 0
    if args.engine == 'Bing' and args.driver == 'api':
        # Fetch the next page only if successful downloads are still missing.
        # Do not restart search at page one after a rejection.
        batches = crawler.iter_bing_image_batches(
            args.keywords, face_only=args.face_only, safe_mode=args.safe_mode,
            proxy_type=proxy_type, proxy=proxy,
            image_type=args.type, color=args.color)
    else:
        reserve_limit = target + max(35, target * 2)
        batches = [crawler.crawl_image_urls(
            args.keywords, engine=args.engine, max_number=reserve_limit,
            face_only=args.face_only, safe_mode=args.safe_mode,
            proxy_type=proxy_type, proxy=proxy,
            browser=args.driver, image_type=args.type, color=args.color)]
    for batch_number, batch in enumerate(batches, 1):
        remaining = target - successes
        print(f"## Phase: Downloading batch {batch_number}; {successes}/{target} successful; {remaining} remaining")
        successes += downloader.download_images(
            image_urls=batch, dst_dir=args.output,
            concurrency=args.num_threads, timeout=args.timeout,
            proxy_type=proxy_type, proxy=proxy,
            file_prefix=args.engine, target=remaining, saved_paths=saved_paths)
        if successes >= target:
            print('Download target reached; no more search pages needed.')
            break
        print(f'Refill needed: {target - successes} more successful downloads')
    print(f'Final download result: {successes}/{target} successful; {max(0, target-successes)} missing.')
    if successes < target:
        print('Partial result: search ended before target; see search stop reason above.')

    if args.finish_images and saved_paths:
        print(f"## Phase: Finishing {len(saved_paths)} new images to Desktop/Clips")
        from image_tools import process_paths
        process_paths(saved_paths, group=args.keywords)
    print("Finished.")


if __name__ == '__main__':
    main(sys.argv[1:])
