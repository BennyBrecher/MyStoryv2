import os
import base64
import time
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

from openai import OpenAI, RateLimitError, APIError
from dotenv import load_dotenv

load_dotenv()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# ------------------------------------------------------------
# Configuration
# ------------------------------------------------------------

# Story configurations (unchanged shape, app.py relies on this)
STORY_CONFIG = {
    "littlered": {
        "cover": "pictures/covers/rizzy.png",
        "pages_dir": "pictures/pages/littlered",
        "skip_pages": [8, 9],
        "total_pages": 12,
    },
    "jackbeanstalk": {
        "cover": "pictures/covers/jackbeanstalk.jpg",
        "pages_dir": "pictures/pages/jackbeanstalk",
        "skip_pages": [],
        "total_pages": 12,
    },
}

# Central place to change models / tuning
IMAGE_MODEL = "gpt-image-1-mini"          # easy to swap to "gpt-image-1/mini"
MAX_PARALLEL_PAGES = 12               # sensible default for rate limits
MAX_RETRIES_COVER = 5
MAX_RETRIES_PAGE = 3


# ------------------------------------------------------------
# Low-level helpers
# ------------------------------------------------------------

def save_image_from_response(response, save_path: str) -> None:
    """Save base64 encoded image from OpenAI response."""
    img_b64 = response.data[0].b64_json
    with open(save_path, "wb") as f:
        f.write(base64.b64decode(img_b64))
    print(f"✓ Saved: {save_path}")


def _call_with_retries(api_call, max_retries: int, page_id: str):
    """
    Execute an API call with simple exponential-backoff retry logic.

    api_call: 0-arg function that makes the OpenAI call.
    max_retries: how many attempts total.
    page_id: string for logging (e.g. 'littlered_page3' or 'COVER').
    """
    for attempt in range(max_retries):
        try:
            print(f"[{page_id}] Attempt {attempt + 1}/{max_retries}")
            return api_call()

        except (RateLimitError, APIError) as e:
            # Only retry if we have attempts left
            if attempt < max_retries - 1:
                wait = (2 ** attempt) + 1  # 1, 3, 7, ...
                print(f"[{page_id}] {e.__class__.__name__}. Waiting {wait}s...")
                time.sleep(wait)
            else:
                # Out of retries -> re-raise and let caller mark failure
                raise

        except Exception:
            # Unexpected error -> re-raise immediately
            raise

    # Should never reach here
    raise RuntimeError(f"[{page_id}] Unexpected retry loop exit")


def _build_prompt(page_role: str, gender: str) -> str:
    """
    Build the prompt for cover/page/tribute.

    page_role: 'cover', 'page', or 'tribute'
    gender: 'boy' or 'girl'
    """
    character_word = "boy" if gender == "boy" else "girl"

    if page_role == "cover":
        context = "on the cover"
    elif page_role == "tribute":
        context = "on the tribute page"
    else:
        context = "on the storybook page"

    return (
        f"Use the second image (the face photo) to seamlessly place that person onto the "
        f"{character_word} character/subject {context}. Keep all text, logos, and layout "
        f"unchanged. Replace only the character's face/head so it looks natural, with "
        f"matching lighting, color, perspective, proportions, and a consistent fairytale "
        f"storybook art style."
    )


# ------------------------------------------------------------
# Single image generator (core)
# ------------------------------------------------------------

def _generate_page_image(*,
                         page_role: str,
                         page_num: int,
                         face_path: str,
                         template_path: str,
                         output_path: str,
                         gender: str,
                         story_type: str,
                         max_retries: int) -> dict:
    """
    Core function that generates a single image (cover, page, or tribute).

    Returns a dict:
      {
        'page_role': 'cover'/'page'/'tribute',
        'page_num': int,
        'status': 'success' or 'failed',
        'output_path': str or None,
        'error': str or None
      }
    """
    # Human-readable id for logs
    if page_role == "page":
        page_id = f"{story_type}_page{page_num}"
    elif page_role == "cover":
        page_id = f"{story_type}_COVER"
    else:
        page_id = f"{story_type}_TRIBUTE"

    prompt = _build_prompt(page_role, gender)

    try:
        def api_call():
            with open(template_path, "rb") as base_img, open(face_path, "rb") as face:
                return client.images.edit(
                    model=IMAGE_MODEL,
                    image=[base_img, face],
                    prompt=prompt,
                    size="auto",
                )

        response = _call_with_retries(api_call, max_retries=max_retries, page_id=page_id)
        save_image_from_response(response, output_path)

        return {
            "page_role": page_role,
            "page_num": page_num,
            "status": "success",
            "output_path": output_path,
            "error": None,
        }

    except Exception as e:
        msg = str(e)
        print(f"✗ Failed to generate {page_id}: {msg}")
        return {
            "page_role": page_role,
            "page_num": page_num,
            "status": "failed",
            "output_path": None,
            "error": msg,
        }


# ------------------------------------------------------------
# Public helper used by /retry_page (API stable)
# ------------------------------------------------------------

def generate_single_page(page_num: int,
                         face_path: str,
                         page_template_path: str,
                         output_path: str,
                         gender: str,
                         story_type: str) -> dict:
    """
    Generate a single **story page** (used by /retry_page).

    This is a thin wrapper around the core generator with page_role='page'.
    """
    return _generate_page_image(
        page_role="page",
        page_num=page_num,
        face_path=face_path,
        template_path=page_template_path,
        output_path=output_path,
        gender=gender,
        story_type=story_type,
        max_retries=MAX_RETRIES_PAGE,
    )


# ------------------------------------------------------------
# Main function used by /generate_story
# ------------------------------------------------------------

def generate_storybook_parallel(face_path: str,
                                story_type: str,
                                child_name: str,
                                gender: str,
                                book_output_dir: str,
                                progress_callback=None) -> dict:
    """
    Generate the whole storybook with parallel page generation.

    Args:
        face_path: path to uploaded face image
        story_type: "littlered" or "jackbeanstalk"
        child_name: child's name (unused here but useful for logging)
        gender: "boy" or "girl"
        book_output_dir: directory where all images will be written
        progress_callback: function(page_type, page_num, status, error_msg)

    Returns:
        {
          'cover':   {'status': ..., 'path': ..., 'error': ...},
          'pages':   { 1: {...}, 2: {...}, ... },
          'tribute': {'status': ..., 'path': ..., 'error': ...} or None,
          'all_successful': bool
        }
    """
    config = STORY_CONFIG.get(story_type)
    if not config:
        raise ValueError(f"Unknown story type: {story_type}")

    os.makedirs(book_output_dir, exist_ok=True)

    cover_template = config["cover"]
    pages_dir = config["pages_dir"]
    skip_pages = config["skip_pages"]
    total_pages = config["total_pages"]

    results = {
        "cover": None,
        "pages": {},
        "tribute": None,
        "all_successful": False,
    }

    def notify(page_type: str, page_num: int, status: str, error_msg: str | None = None):
        """Call the external progress callback if provided."""
        if progress_callback:
            progress_callback(page_type, page_num, status, error_msg)

    # -------------------------------
    # 1) Cover (generated first)
    # -------------------------------
    print("Generating cover...")
    notify("cover", 0, "generating")

    cover_output = os.path.join(book_output_dir, "cover.png")
    cover_result = _generate_page_image(
        page_role="cover",
        page_num=0,
        face_path=face_path,
        template_path=cover_template,
        output_path=cover_output,
        gender=gender,
        story_type=story_type,
        max_retries=MAX_RETRIES_COVER,
    )
    results["cover"] = {
        "status": cover_result["status"],
        "path": cover_result["output_path"],
        "error": cover_result["error"],
    }
    notify("cover", 0, cover_result["status"], cover_result["error"])

    # NOTE: we do NOT abort if cover fails; the session will end up 'partial'
    # and the frontend can decide whether to retry or block finalize.

    # -------------------------------
    # 2) Prepare tasks for pages
    # -------------------------------
    page_tasks = []
    for i in range(1, total_pages + 1):
        template_path = os.path.join(pages_dir, f"page{i}.png")

        if not os.path.exists(template_path):
            print(f"⊘ Skipping missing page {i}: {template_path}")
            continue

        # Pages that don't contain the main character: just copy
        if i in skip_pages:
            output_path = os.path.join(book_output_dir, f"page{i}.png")
            shutil.copy(template_path, output_path)
            results["pages"][i] = {
                "page_role": "page",
                "page_num": i,
                "status": "success",
                "output_path": output_path,
                "error": None,
            }
            notify("page", i, "success", None)
            print(f"✓ Page {i} copied (no character edit)")
            continue

        # Add to parallel generation queue
        page_tasks.append({
            "page_num": i,
            "template_path": template_path,
            "output_path": os.path.join(book_output_dir, f"page{i}.png"),
        })

    # -------------------------------
    # 3) Generate pages in parallel
    # -------------------------------
    if page_tasks:
        print(f"\n🚀 Generating {len(page_tasks)} pages in parallel...")

        max_workers = min(MAX_PARALLEL_PAGES, len(page_tasks))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_page = {
                executor.submit(
                    _generate_page_image,
                    page_role="page",
                    page_num=task["page_num"],
                    face_path=face_path,
                    template_path=task["template_path"],
                    output_path=task["output_path"],
                    gender=gender,
                    story_type=story_type,
                    max_retries=MAX_RETRIES_PAGE,
                ): task["page_num"]
                for task in page_tasks
            }

            # Mark all as "generating" up front
            for page_num in future_to_page.values():
                notify("page", page_num, "generating", None)

            # Handle completions
            for future in as_completed(future_to_page):
                page_num = future_to_page[future]
                result = future.result()
                results["pages"][page_num] = {
                    "page_role": result["page_role"],
                    "page_num": result["page_num"],
                    "status": result["status"],
                    "output_path": result["output_path"],
                    "error": result["error"],
                }

                if result["status"] == "success":
                    notify("page", page_num, "success", None)
                    print(f"✓ Page {page_num} complete!")
                else:
                    notify("page", page_num, "failed", result["error"])
                    print(f"✗ Page {page_num} failed: {result['error']}")

    # -------------------------------
    # 4) Tribute page (if template exists)
    # -------------------------------
    tribute_template = os.path.join(pages_dir, "tribute.png")
    if os.path.exists(tribute_template):
        print("\nGenerating tribute page...")
        notify("tribute", 0, "generating", None)

        tribute_output = os.path.join(book_output_dir, "tribute.png")
        tribute_result = _generate_page_image(
            page_role="tribute",
            page_num=0,
            face_path=face_path,
            template_path=tribute_template,
            output_path=tribute_output,
            gender=gender,
            story_type=story_type,
            max_retries=MAX_RETRIES_PAGE,
        )

        results["tribute"] = {
            "status": tribute_result["status"],
            "path": tribute_result["output_path"],
            "error": tribute_result["error"],
        }
        notify("tribute", 0, tribute_result["status"], tribute_result["error"])
    else:
        results["tribute"] = None

    # -------------------------------
    # 5) Compute overall success flag
    # -------------------------------
    cover_ok = results["cover"]["status"] == "success"

    # Only count pages that actually exist in results["pages"]
    all_pages_ok = all(
        page_info.get("status") == "success"
        for page_info in results["pages"].values()
    )

    # Tribute is "required if present": if there is a tribute result, it must succeed
    if results["tribute"] is None:
        tribute_ok = True
    else:
        tribute_ok = results["tribute"]["status"] == "success"

    results["all_successful"] = cover_ok and all_pages_ok and tribute_ok

    print(
        f"\n{'✅' if results['all_successful'] else '⚠️'} Generation complete! "
        f"Pages ok: {sum(1 for p in results['pages'].values() if p['status'] == 'success')}"
        f"/{len(results['pages'])}, cover_ok={cover_ok}, tribute_ok={tribute_ok}"
    )

    return results
