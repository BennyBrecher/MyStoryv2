from flask import Flask, render_template, request, jsonify, send_file
from werkzeug.utils import secure_filename
import os
import threading
import datetime

from parallel_generator import (
    generate_storybook_parallel,
    generate_single_page,
    STORY_CONFIG,
)
from make_pdf import create_pdf

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = "pictures/uploads"
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB max

# Ensure upload directory exists
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

# In-memory session tracking
generation_sessions = {}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/generate_story", methods=["POST"])
def generate_story():
    """Start parallel book generation in a background thread."""
    try:
        # --- Get form data ---
        face_file = request.files.get("face_image")
        story_type = request.form.get("story")
        child_name = request.form.get("child_name", "Hero")
        gender = request.form.get("gender", "boy")

        # --- Validate input ---
        if not face_file:
            return jsonify({"error": "No face image uploaded"}), 400
        if not story_type:
            return jsonify({"error": "No story type selected"}), 400
        if not child_name.strip():
            return jsonify({"error": "Please enter a name"}), 400
        if story_type not in STORY_CONFIG:
            return jsonify({"error": f"Unknown story type: {story_type}"}), 400

        # --- Save uploaded face image ---
        filename = secure_filename(face_file.filename)
        face_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        face_file.save(face_path)

        # --- Create session id & output dir ---
        session_id = f"{child_name.replace(' ', '_')}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        book_output_dir = os.path.join("pictures", "out", session_id)
        os.makedirs(book_output_dir, exist_ok=True)

        print(f"✓ New session: {session_id}")
        print(f"  Story: {story_type}, Name: {child_name}, Gender: {gender}")

        # --- Initialize session state ---
        generation_sessions[session_id] = {
            "status": "generating",       # 'generating' | 'partial' | 'complete' | 'failed'
            "face_path": face_path,
            "story_type": story_type,
            "child_name": child_name,
            "gender": gender,
            "book_output_dir": book_output_dir,
            "pages": {
                "cover": {"status": "pending", "error": None, "image_url": None},
                "pages": {i: {"status": "pending", "error": None, "image_url": None}
                          for i in range(1, STORY_CONFIG[story_type]["total_pages"] + 1)},
                "tribute": {"status": "pending", "error": None, "image_url": None},
            },
            "pdf_path": None,
            "pdf_ready": False,
            "error": None,
            "generation_results": None,   # raw results dict from parallel_generator
        }

        # --- Progress callback for parallel_generator ---
        def update_progress(page_type, page_num, status, error_msg=None):
            """
            page_type: 'cover' | 'page' | 'tribute'
            page_num: int (for pages) or 0 for cover/tribute
            status:   'pending' | 'generating' | 'success' | 'failed'
            """
            session = generation_sessions[session_id]

            if page_type == "cover":
                session["pages"]["cover"]["status"] = status
                session["pages"]["cover"]["error"] = error_msg
                # image_url will be valid once the PNG exists; frontend will call /preview
                if status == "success":
                    session["pages"]["cover"]["image_url"] = (
                        f"/preview/{session_id}/cover.png"
                    )

            elif page_type == "page":
                if page_num in session["pages"]["pages"]:
                    is_skipped = page_num in STORY_CONFIG[session["story_type"]]["skip_pages"]
                    session["pages"]["pages"][page_num]["skipped"] = is_skipped
                    session["pages"]["pages"][page_num]["status"] = status
                    session["pages"]["pages"][page_num]["error"] = error_msg
                    # image_url will be valid once the PNG exists; frontend will call /preview
                    if status == "success":
                        session["pages"]["pages"][page_num]["image_url"] = (
                            f"/preview/{session_id}/page{page_num}.png"
                        )

            elif page_type == "tribute":
                session["pages"]["tribute"]["status"] = status
                session["pages"]["tribute"]["error"] = error_msg
                # image_url will be valid once the PNG exists; frontend will call /preview
                if status == "success":
                    session["pages"]["tribute"]["image_url"] = (
                        f"/preview/{session_id}/tribute.png"
                    )

            # Log for debugging
            print(f"[{session_id}] {page_type}({page_num}) -> {status}"
                  f"{' - ' + error_msg if error_msg else ''}")

        # --- Background generation job ---
        def generate_in_background():
            try:
                print(f"Starting parallel generation for {session_id}")

                results = generate_storybook_parallel(
                    face_path=face_path,
                    story_type=story_type,
                    child_name=child_name,
                    gender=gender,
                    book_output_dir=book_output_dir,
                    progress_callback=update_progress,
                )

                session = generation_sessions[session_id]
                session["generation_results"] = results
                session["status"] = "complete" if results["all_successful"] else "partial"

                print(f"✓ Generation finished for {session_id}")
                print(f"  all_successful={results['all_successful']}")

            except Exception as e:
                print(f"✗ Generation error for {session_id}: {e}")
                import traceback

                traceback.print_exc()
                session = generation_sessions[session_id]
                session["status"] = "failed"
                session["error"] = str(e)

        # --- Launch background thread ---
        thread = threading.Thread(target=generate_in_background, daemon=True)
        thread.start()

        # Return session id immediately
        return jsonify({"success": True, "session_id": session_id})

    except Exception as e:
        print(f"✗ Error starting generation: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/status/<session_id>")
def get_status(session_id):
    """Get current generation status (used by main.js to update the grid)."""
    if session_id not in generation_sessions:
        return jsonify({"error": "Session not found"}), 404

    session = generation_sessions[session_id]
    pages = session["pages"]["pages"]

    total = len(pages)
    completed = sum(1 for p in pages.values() if p["status"] == "success")
    failed = sum(1 for p in pages.values() if p["status"] == "failed")
    generating = sum(1 for p in pages.values() if p["status"] == "generating")

    return jsonify({
        "status": session["status"],          # 'generating' | 'partial' | 'complete' | 'failed'
        "pages": session["pages"],            # includes cover, pages, tribute
        "progress": {
            "total": total,
            "completed": completed,
            "failed": failed,
            "generating": generating,
            "percent": int((completed / total) * 100) if total > 0 else 0,
        },
        "pdf_ready": session["pdf_ready"],
        "error": session.get("error"),
    })


@app.route("/retry_page/<session_id>/<int:page_num>", methods=["POST"])
def retry_page(session_id, page_num):
    """Retry generating a specific story page."""
    if session_id not in generation_sessions:
        return jsonify({"error": "Session not found"}), 404

    session = generation_sessions[session_id]

    if page_num not in session["pages"]["pages"]:
        return jsonify({"error": "Page number out of range"}), 400

    #Block retries on static (skipped) pages that the users face isnt in
    story_type = session["story_type"]
    if page_num in STORY_CONFIG[story_type]["skip_pages"]:
        return jsonify({"error": "This page is static and cannot be regenerated."}), 400

    # Mark page as regenerating in UI
    session["pages"]["pages"][page_num]["status"] = "generating"
    session["pages"]["pages"][page_num]["error"] = None

    def regenerate():
        try:
            face_path = session["face_path"]
            story_type = session["story_type"]
            gender = session["gender"]
            book_output_dir = session["book_output_dir"]

            config = STORY_CONFIG[story_type]
            page_template_path = os.path.join(config["pages_dir"], f"page{page_num}.png")
            output_path = os.path.join(book_output_dir, f"page{page_num}.png")

            print(f"Retrying page {page_num} for session {session_id}")

            result = generate_single_page(
                page_num=page_num,
                face_path=face_path,
                page_template_path=page_template_path,
                output_path=output_path,
                gender=gender,
                story_type=story_type,
            )

            # Update session page state
            session["pages"]["pages"][page_num]["status"] = result["status"]
            session["pages"]["pages"][page_num]["error"] = result.get("error")
            session["pages"]["pages"][page_num]["image_url"] = (
                f"/preview/{session_id}/page{page_num}.png"
                if result["status"] == "success"
                else None
            )

            # Also update raw generation_results if present
            if session.get("generation_results") and "pages" in session["generation_results"]:
                session["generation_results"]["pages"][page_num] = {
                    "page_role": result["page_role"],
                    "page_num": result["page_num"],
                    "status": result["status"],
                    "output_path": result["output_path"],
                    "error": result["error"],
                }

            print(
                f"{'✓' if result['status'] == 'success' else '✗'} "
                f"Retry page {page_num}: {result['status']}"
            )

            # Recompute overall session status after this retry
            try:
                cover_ok = session["pages"]["cover"]["status"] == "success"
                page_states = session["pages"]["pages"]
                tribute_status = session["pages"]["tribute"]["status"]

                all_pages_ok = all(p["status"] == "success" for p in page_states.values())

                # Tribute: treat 'pending' as "doesn't exist / not required"
                if tribute_status == "failed":
                    tribute_ok = False
                else:
                    tribute_ok = True

                session["status"] = "complete" if (cover_ok and all_pages_ok and tribute_ok) else "partial"
            except Exception as e2:
                print(f"Warning: could not recompute session status after retry: {e2}")

        except Exception as e:
            print(f"✗ Retry failed for {session_id} page {page_num}: {e}")
            session["pages"]["pages"][page_num]["status"] = "failed"
            session["pages"]["pages"][page_num]["error"] = str(e)

    thread = threading.Thread(target=regenerate, daemon=True)
    thread.start()

    return jsonify({"success": True, "message": f"Retrying page {page_num}"})


@app.route("/finalize/<session_id>", methods=["POST"])
def finalize_book(session_id):
    """
    Create the final PDF from all generated pages.

    Frontend should only call this when everything is green,
    but we re-validate here to be safe.
    """
    if session_id not in generation_sessions:
        return jsonify({"error": "Session not found"}), 404

    session = generation_sessions[session_id]

    # Require that generation has at least finished once
    results = session.get("generation_results")
    if not results:
        return jsonify({"error": "Generation not finished yet"}), 400

    # Check statuses in session["pages"]
    cover_status = session["pages"]["cover"]["status"]
    page_states = session["pages"]["pages"]
    tribute_status = session["pages"]["tribute"]["status"]

    all_pages_ok = all(p["status"] == "success" for p in page_states.values())
    cover_ok = cover_status == "success"

    if tribute_status == "failed":
        tribute_ok = False
    elif tribute_status == "success":
        tribute_ok = True
    else:
        # 'pending' or 'generating' → not ready
        tribute_ok = False

    if not (cover_ok and all_pages_ok and tribute_ok):
        return jsonify({
            "error": "Not all pages are ready. Please retry failed pages before finalizing."
        }), 400

    try:
        book_output_dir = session["book_output_dir"]
        pdf_filename = f"{session['child_name']}_{session['story_type']}_storybook.pdf"

        print(f"Creating PDF for session {session_id}")
        pdf_path = create_pdf(book_output_dir, pdf_filename)

        if not pdf_path or not os.path.exists(pdf_path):
            return jsonify({"error": "PDF creation failed"}), 500

        session["pdf_path"] = pdf_path
        session["pdf_ready"] = True

        print(f"✓ PDF ready: {pdf_path}")

        return jsonify({"success": True, "message": "PDF created successfully"})

    except Exception as e:
        print(f"✗ PDF error for {session_id}: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/download/<session_id>")
def download_pdf(session_id):
    """Download the finalized PDF."""
    if session_id not in generation_sessions:
        return jsonify({"error": "Session not found"}), 404

    session = generation_sessions[session_id]

    if not session["pdf_ready"]:
        return jsonify({"error": "PDF not ready yet. Click Finalize Book first."}), 400

    pdf_path = session["pdf_path"]
    if not pdf_path or not os.path.exists(pdf_path):
        return jsonify({"error": "PDF file not found"}), 404

    return send_file(
        pdf_path,
        as_attachment=True,
        download_name=os.path.basename(pdf_path),
    )


@app.route("/preview/<session_id>/<filename>")
def preview_image(session_id, filename):
    """Serve individual generated images for the page grid previews."""
    if session_id not in generation_sessions:
        return "Session not found", 404

    session = generation_sessions[session_id]
    image_path = os.path.join(session["book_output_dir"], filename)

    if not os.path.exists(image_path):
        return "Image not found", 404

    return send_file(image_path, mimetype="image/png")


if __name__ == "__main__":
    print("🚀 Fairy Tale Generator v2")
    app.run(debug=True)
