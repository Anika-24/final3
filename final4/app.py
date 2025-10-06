from flask import Flask, request, jsonify # type: ignore
from flask_cors import CORS
import os
import json 
from werkzeug.utils import secure_filename
from google import genai
from google.genai import types

# --- 0. CONFIGURATION & MOCK DATA STORE ---
# NOTE: The API key is now loaded from the environment variable GEMINI_API_KEY
# If the environment variable is not set, it falls back to the hardcoded value below for testing.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "AIzaSyBDpYpE-q3GV2C-By4k3_dFrGFfZAcu9NU")

PANTRY = [
    {"name": "Milk (2%)", "status": "expiring_soon", "expiry_days": 3},
    {"name": "Flour (All-purpose)", "status": "ok", "expiry_days": 180},
    {"name": "Eggs", "status": "ok", "expiry_days": 14},
]

GROCERY_LIST = [
    "Butter",
    "Tomato Sauce",
]

# --- 1. MIME TYPE UTILITY (FIX FOR SCANNING ISSUE) ---

def _get_mime_type_from_filepath(filepath: str) -> str:
    """Infers the MIME type from the file extension for Gemini Vision API."""
    filename = os.path.basename(filepath)
    extension = filename.rsplit('.', 1)[-1].lower()
    
    if extension in ('jpg', 'jpeg'):
        return 'image/jpeg'
    elif extension == 'png':
        return 'image/png'
    elif extension == 'webp':
        return 'image/webp'
    return 'application/octet-stream' # Default or unknown

# --- 2. DATA MANAGEMENT FUNCTIONS ---

def get_current_inventory():
    """Returns the current pantry inventory data."""
    return PANTRY

def get_grocery_list():
    """Returns the current grocery list."""
    return GROCERY_LIST

def add_to_pantry(item_name: str):
    """Adds a new item to the pantry (used by OCR confirmed items)."""
    # Simple check to prevent immediate duplicates, assuming fresh item
    if not any(item['name'].lower() == item_name.lower() for item in PANTRY):
        PANTRY.append({"name": item_name, "status": "ok", "expiry_days": 90})
        return True
    return False

def add_to_grocery_list(item_name: str) -> bool:
    """Adds an item to the grocery list (used by the Gemini tool)."""
    normalized_name = item_name.strip().lower()
    if normalized_name not in [item.lower() for item in GROCERY_LIST]:
        GROCERY_LIST.append(item_name)
        return True
    return False

def find_item_in_pantry(item_name: str) -> str:
    """Checks the current pantry inventory for a specific item (used by the Gemini tool)."""
    normalized_name = item_name.lower()
    found_items = [
        item for item in PANTRY 
        if normalized_name in item['name'].lower()
    ]
    
    if not found_items:
        return f"The pantry does not currently contain '{item_name}'. You might need to buy it."
    
    # Return a concise summary for the model
    summaries = [f"{item['name']} (Status: {item['status']})" for item in found_items]
    return f"In the pantry: {', '.join(summaries)}. Use this to inform your conversational response."

# --- 3. LIVE OCR FUNCTION (Using Gemini Vision) ---

def scan_receipt_with_gemini(filepath: str):
    """
    Scans a receipt using the Gemini 2.5 Flash model with structured output.
    This replaces the mock function with a real API call.
    """
    global gemini_client # Access the initialized client

    if not gemini_client:
        print("ERROR: Gemini client is not available for receipt scanning.")
        return None

    try:
        # 1. Read the image file and encode it to base64
        with open(filepath, "rb") as f:
            image_data = f.read()

        # FIX: Dynamically determine the MIME type based on file extension
        mime_type = _get_mime_type_from_filepath(filepath)
        
        # 2. Define the structured output schema
        schema = {
            "type": "ARRAY",
            "description": "A list of food items and their prices extracted from the receipt.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING", "description": "The name of the food item, e.g., 'Whole Milk' or 'Apples'."},
                    "price": {"type": "NUMBER", "description": "The price of the item as a floating point number (e.g., 4.99)."},
                },
                "required": ["name", "price"]
            }
        }
        
        # 3. Define the prompt and image parts
        parts = [
    # USE THIS LINE: Constructor with keyword argument
    types.Part(text=prompt_text),
    
    # This line is fine
    types.Part.from_bytes(data=image_data, mime_type=mime_type), 
]
        
        # 4. Call the Gemini API for structured generation
        response = gemini_client.models.generate_content(
            model='gemini-2.5-flash',
            contents=parts,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=schema,
            )
        )
        
        # 5. Parse the JSON response
        if response.text:
            # The response text is a JSON string matching the schema
            extracted_data = json.loads(response.text)
            print(f"Successfully extracted {len(extracted_data)} items from receipt.")
            return extracted_data
        
        return None

    except Exception as e:
        print(f"ERROR during receipt scanning with Gemini: {e}")
        # Fallback in case of API or parsing error
        return None 

# --- 4. FLASK APP SETUP ---

app = Flask(__name__)
# IMPORTANT: Updated CORS to accept port 5001 for consistency
CORS(app, resources={r"/api/*": {"origins": ["http://127.0.0.1:5001", "http://localhost:5001", "null"]}})

UPLOAD_FOLDER = 'uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

# --- 5. CHATBOT CONFIGURATION ---

USER_ALLERGIES = ["Lactose", "Peanuts"] 
ALLERGY_INFO = f"The user is strictly allergic to: {', '.join(USER_ALLERGIES)}."

SYSTEM_PROMPT = (
    "You are the 'Pantry Twin', a helpful, friendly, and smart kitchen assistant. "
    "Your goal is to answer questions conversationally and accurately. "
    "You can use your general knowledge, but you MUST prioritize the user's PANTRY SUMMARY and ALLERGIES when suggesting recipes or food items. "
    "Use the available tools (add_to_grocery_list, find_item_in_pantry) when appropriate. "
    "**MODE 2: GROCERY LIST BUILDING.** If the user asks for a dish or needs an item that requires items not in the pantry, you MUST suggest 2-3 key ingredients they would need to buy. **To suggest buying an item, you MUST call the `add_to_grocery_list` tool.** "
    "You can answer general questions about food, recipes, or inventory without using a tool command. "
    f"IMPORTANT: {ALLERGY_INFO}"
)

# Define the tools available to the Gemini conversational model
tools = [add_to_grocery_list, find_item_in_pantry] 

# Global variable to store the chat session
gemini_client = None
chat_session = None
CONVERSATIONAL_MODEL = 'gemini-2.5-flash'


def initialize_chatbot():
    """Initializes the Gemini client and starts a new chat session."""
    global gemini_client, chat_session
    
    try:
        if GEMINI_API_KEY and GEMINI_API_KEY != "YOUR_API_KEY_HERE":
            # Initialize client with the API key
            gemini_client = genai.Client(api_key=GEMINI_API_KEY)
            print("INFO: Gemini Client initialized.")
        else:
            # Initialize client without API key (will use environment variable or fail)
            gemini_client = genai.Client() 
            print("INFO: Gemini Client initialized (using environment variable or hardcoded fallback).")

        # Tools must be passed inside the config object when using chats.create
        chat_session = gemini_client.chats.create(
            model=CONVERSATIONAL_MODEL,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.7,
                tools=tools
            ),
        )
        print("INFO: New persistent chat session created.")
        
    except Exception as e:
        print(f"ERROR: Gemini Client or Chat Session failed to initialize. Error: {e}")
        import traceback
        traceback.print_exc()
        gemini_client = None
        chat_session = None

        
# --- 6. UTILITY FUNCTIONS ---
def allowed_file(filename):
    """Checks if the uploaded file extension is allowed."""
    return '.' in filename and \
                filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# --- 7. API ENDPOINTS ---

@app.route('/api/pantry', methods=['GET'])
def get_pantry():
    return jsonify(get_current_inventory())

@app.route('/api/grocery_list', methods=['GET'])
def get_grocery_list_endpoint():
    return jsonify(get_grocery_list())
    
@app.route('/api/reset_chat', methods=['POST'])
def reset_chat_session():
    """NEW ENDPOINT: Resets the current persistent chat session, effectively clearing the history."""
    # Re-initialize the chatbot, which creates a brand new chat_session
    initialize_chatbot() 
    if chat_session:
        return jsonify({"status": "success", "message": "Chat session reset successfully."})
    else:
        return jsonify({"status": "error", "message": "Failed to initialize new chat session."}), 500


@app.route('/api/add_scanned_items', methods=['POST'])
def add_scanned_items():
    data = request.get_json()
    if not data or 'items' not in data:
        return jsonify({"status": "error", "message": "Invalid data format. 'items' list required."}), 400

    items_to_add = data['items']
    added_count = 0
    
    for item in items_to_add:
        # Ensure the item object has a 'name' key before trying to add it
        if 'name' in item and add_to_pantry(item['name']):
            added_count += 1
            
    return jsonify({
        "status": "success", 
        "message": f"Successfully added {added_count} items to the pantry.",
        "added_count": added_count
    })

@app.route('/api/scan_receipt_live', methods=['POST'])
def scan_receipt_live():
    if 'file' not in request.files:
        return jsonify({"status": "error", "message": "No file part"}), 400
    
    file = request.files['file']
    if file.filename == '' or not allowed_file(file.filename):
        return jsonify({"status": "error", "message": "No selected file or file type not allowed"}), 400

    if file:
        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        
        file.save(filepath)
        
        try:
            # Call the LIVE OCR utility function
            extracted_items = scan_receipt_with_gemini(filepath)
            
            if extracted_items is not None:
                # The frontend expects a list of items with name and price
                return jsonify({"status": "success", "items": extracted_items})
            else:
                return jsonify({"status": "error", "message": "Failed to extract items. Check console for errors."}), 500
        
        finally:
            # Clean up the file after processing
            if os.path.exists(filepath):
                 os.remove(filepath)

@app.route('/api/chat_history', methods=['GET'])
def get_chat_history():
    """
    Retrieves the current conversation history from the Gemini chat session.
    """
    global chat_session
    
    if not chat_session:
        return jsonify({"status": "error", "message": "Chatbot not initialized."}), 503
        
    try:
        history = chat_session.get_history()
        # Format the history for the frontend
        formatted_history = []
        for message in history:
            # Filter for text parts and ignore tool-related parts when showing history
            if message.role in ["user", "model"] and message.parts:
                # Find the first part that contains text
                text_part = next((p for p in message.parts if p.text), None)
                if text_part:
                    formatted_history.append({
                        "role": message.role,
                        # Clean up any residual context from the beginning of the user message
                        "text": text_part.text.split("--- USER QUESTION ---\n")[-1]
                    })
        
        return jsonify({"status": "success", "history": formatted_history})
    except Exception as e:
        print(f"ERROR retrieving chat history: {e}")
        return jsonify({"status": "error", "message": "Failed to retrieve history."}), 500


@app.route('/api/converse', methods=['POST'])
def converse():
    """Handles conversational requests with the Gemini Pantry Twin, including tool use."""
    global chat_session

    if not chat_session:
        # Re-initialize the chat session if it was lost (e.g., due to a server restart)
        initialize_chatbot()
        if not chat_session:
             return jsonify({"status": "error", "message": "Gemini Chatbot is not initialized (API Key missing or invalid)."}), 503

    data = request.get_json()
    question = data.get('question')

    if not question:
        return jsonify({"status": "error", "message": "No question provided."}), 400
    
    # Get current pantry and grocery list data to inject into the prompt
    # *** CRITICAL FIX APPLIED HERE: get_current_inventory() instead of get_pantry_inventory() ***
    pantry_summary = "Current Pantry Items: " + ", ".join([item['name'] for item in get_current_inventory()]) 
    list_summary = "Current Grocery List: " + ", ".join(get_grocery_list())
    
    # Combine context and user question
    # IMPORTANT: We prepend the context to the user message on every turn
    full_prompt = (
        f"--- CONTEXT ---\n"
        f"Pantry: {pantry_summary}\n"
        f"List: {list_summary}\n"
        f"--- USER QUESTION ---\n{question}"
    )
    
    try:
        # 1. First call: Send user prompt to the persistent chat session
        response = chat_session.send_message(full_prompt)

        # Check if the model decided to call a function/tool
        if response.function_calls:
            tool_responses = []
            func_args = {}
            
            for call in response.function_calls:
                func_name = call.name
                # Map tool names back to actual functions in this script
                if func_name == 'add_to_grocery_list':
                    func = add_to_grocery_list
                elif func_name == 'find_item_in_pantry':
                    func = find_item_in_pantry
                else:
                    func = None

                if func:
                    func_args = dict(call.args)
                    result = func(**func_args)
                    
                    # This is the correct way to handle function responses for the Gemini API
                    tool_responses.append(
                        types.Content(
                            role="tool",
                            parts=[types.Part.from_function_response(
                                name=func_name, 
                                response={"result": result}
                            )]
                        )
                    )
            
            # 2. Second call: Send the tool output back to the persistent chat session
            final_response = chat_session.send_message(
                contents=tool_responses
            )
            
            # Determine if the action was adding to the grocery list
            is_list_action = any(call.name == "add_to_grocery_list" for call in response.function_calls)
            item_name_used = func_args.get('item_name', 'Unknown Item') if response.function_calls else 'Unknown Item'

            if is_list_action:
                return jsonify({
                    "status": "action_success",
                    "action": "ADD_TO_LIST",
                    "message": final_response.text,
                    "item": item_name_used
                })
            else:
                return jsonify({"status": "success", "response": final_response.text})

        else:
            # Standard conversational response (no tool use)
            return jsonify({"status": "success", "response": response.text})

    except Exception as e:
        print(f"An unexpected error occurred during conversation: {e}")
        return jsonify({"status": "error", "message": f"Server error: {e}"}), 500


# --- 8. FRONTEND HTML/JAVASCRIPT (Deployment Fix) ---

# We use a multi-line string to hold the entire HTML/CSS/JS frontend.
# This allows Flask to serve the page directly and avoid CORS issues.
FRONTEND_HTML = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Pantry Twin Navigator</title>
    <style>
        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: #1a1d2e;
            color: #e0e0e0;
            display: flex;
            height: 100vh;
            overflow: hidden;
        }

        /* Chat History Sidebar */
        .history-sidebar {
            width: 260px;
            background: #16192b;
            border-right: 1px solid #2d3142;
            display: flex;
            flex-direction: column;
            transition: transform 0.3s ease;
        }

        .history-sidebar.collapsed {
            transform: translateX(-260px);
        }

        .history-header {
            padding: 20px;
            border-bottom: 1px solid #2d3142;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }

        .new-chat-btn {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            padding: 10px 15px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 14px;
            font-weight: 600;
            transition: transform 0.2s;
            display: flex;
            align-items: center;
            gap: 8px;
            width: 100%;
        }

        .new-chat-btn:hover {
            transform: scale(1.05);
        }

        .history-list {
            flex: 1;
            overflow-y: auto;
            padding: 10px;
        }

        .history-item {
            padding: 12px 15px;
            margin-bottom: 5px;
            background: #1a1d2e;
            border-radius: 8px;
            cursor: pointer;
            transition: all 0.2s;
            border: 1px solid transparent;
            display: flex;
            justify-content: space-between;
            align-items: center;
            position: relative;
        }

        .history-item:hover {
            background: #2d3142;
            border-color: #667eea;
        }

        .history-item.active {
            background: #2d3142;
            border-color: #667eea;
        }

        .history-item-content {
            flex: 1;
            min-width: 0;
        }

        .history-item-title {
            font-size: 13px;
            font-weight: 600;
            margin-bottom: 4px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .history-item-preview {
            font-size: 11px;
            color: #888;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }

        .history-item-date {
            font-size: 10px;
            color: #666;
            margin-top: 4px;
        }

        .delete-chat-btn {
            background: transparent;
            border: none;
            color: #888;
            cursor: pointer;
            padding: 5px 8px;
            border-radius: 5px;
            transition: all 0.2s;
            opacity: 0;
            font-size: 16px;
        }

        .history-item:hover .delete-chat-btn {
            opacity: 1;
        }

        .delete-chat-btn:hover {
            background: #ef4444;
            color: white;
        }

        .toggle-history-btn {
            position: fixed;
            top: 20px;
            left: 20px;
            background: #2d3142;
            color: white;
            border: none;
            padding: 10px;
            border-radius: 8px;
            cursor: pointer;
            z-index: 1000;
            transition: all 0.2s;
        }

        .toggle-history-btn:hover {
            background: #3d4152;
        }

        /* Main Content */
        .main-content {
            flex: 1;
            display: flex;
            overflow: hidden;
        }

        .left-panel {
            width: 380px;
            background: #16192b;
            padding: 30px;
            overflow-y: auto;
            border-right: 1px solid #2d3142;
        }

        .header {
            margin-bottom: 30px;
        }

        h1 {
            font-size: 28px;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 10px;
        }

        .subtitle {
            color: #888;
            font-size: 13px;
        }

        .section {
            margin-bottom: 25px;
        }

        .section-header {
            display: flex;
            align-items: center;
            gap: 10px;
            margin-bottom: 15px;
            font-size: 16px;
            font-weight: 600;
            color: #f4a261;
        }

        .inventory-item, .list-item {
            background: #1a1d2e;
            padding: 15px;
            border-radius: 10px;
            margin-bottom: 10px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            border: 1px solid #2d3142;
        }

        .status-badge {
            padding: 5px 12px;
            border-radius: 20px;
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
        }

        .status-ok {
            background: #10b981;
            color: white;
        }

        .status-warning {
            background: #f59e0b;
            color: white;
        }

        .status-needed {
            background: #6366f1;
            color: white;
        }

        /* Chat Panel */
        .chat-panel {
            flex: 1;
            display: flex;
            flex-direction: column;
            background: #1a1d2e;
        }

        .chat-tabs {
            display: flex;
            border-bottom: 1px solid #2d3142;
            background: #16192b;
        }

        .tab {
            padding: 15px 25px;
            cursor: pointer;
            border: none;
            background: transparent;
            color: #888;
            font-size: 14px;
            font-weight: 600;
            transition: all 0.2s;
            display: flex;
            align-items: center;
            gap: 8px;
        }

        .tab.active {
            color: #10b981;
            border-bottom: 2px solid #10b981;
        }

        .tab:hover {
            color: #e0e0e0;
        }

        .tab-content {
            flex: 1;
            display: none;
            flex-direction: column;
            padding: 20px;
            overflow-y: auto;
        }

        .tab-content.active {
            display: flex;
        }

        .messages {
            flex: 1;
            overflow-y: auto;
            margin-bottom: 20px;
        }

        .message {
            margin-bottom: 20px;
            padding: 15px 20px;
            border-radius: 12px;
            max-width: 85%;
            animation: fadeIn 0.3s ease;
        }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(10px); }
            to { opacity: 1; transform: translateY(0); }
        }

        .message.bot {
            background: #10b981;
            color: white;
            margin-right: auto;
        }

        .message.user {
            background: #2d3142;
            color: #e0e0e0;
            margin-left: auto;
        }

        .message.error {
            background: #ef4444;
            color: white;
            margin-right: auto;
        }

        .input-area {
            display: flex;
            gap: 10px;
            padding: 15px;
            background: #16192b;
            border-radius: 12px;
            border: 1px solid #2d3142;
        }

        .input-area input, .input-area textarea {
            flex: 1;
            padding: 12px 15px;
            background: #1a1d2e;
            border: 1px solid #2d3142;
            border-radius: 8px;
            color: #e0e0e0;
            font-size: 14px;
            resize: none;
            font-family: inherit;
        }

        .input-area input:focus, .input-area textarea:focus {
            outline: none;
            border-color: #667eea;
        }

        .send-btn {
            padding: 12px 25px;
            background: linear-gradient(135deg, #10b981 0%, #059669 100%);
            color: white;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            font-weight: 600;
            transition: transform 0.2s;
        }

        .send-btn:hover {
            transform: scale(1.05);
        }

        .send-btn:disabled {
            opacity: 0.5;
            cursor: not-allowed;
            transform: scale(1);
        }

        .file-input {
            display: none;
        }

        .upload-btn {
            padding: 12px 25px;
            background: #667eea;
            color: white;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            font-weight: 600;
            transition: transform 0.2s;
        }

        .upload-btn:hover {
            transform: scale(1.05);
        }

        .empty-state {
            text-align: center;
            color: #666;
            padding: 40px;
            font-size: 14px;
        }

        .confirm-dialog {
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(0, 0, 0, 0.7);
            display: none;
            justify-content: center;
            align-items: center;
            z-index: 2000;
        }

        .confirm-dialog.show {
            display: flex;
        }

        .confirm-content {
            background: #16192b;
            padding: 30px;
            border-radius: 12px;
            border: 1px solid #2d3142;
            max-width: 400px;
            text-align: center;
        }

        .confirm-content h3 {
            margin-bottom: 15px;
            color: #e0e0e0;
        }

        .confirm-content p {
            color: #888;
            margin-bottom: 25px;
            font-size: 14px;
        }

        .confirm-buttons {
            display: flex;
            gap: 10px;
            justify-content: center;
        }

        .confirm-btn {
            padding: 10px 20px;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            font-weight: 600;
            transition: transform 0.2s;
        }

        .confirm-btn.delete {
            background: #ef4444;
            color: white;
        }

        .confirm-btn.cancel {
            background: #2d3142;
            color: #e0e0e0;
        }

        .confirm-btn:hover {
            transform: scale(1.05);
        }

        /* Scrollbar */
        ::-webkit-scrollbar {
            width: 8px;
        }

        ::-webkit-scrollbar-track {
            background: #16192b;
        }

        ::-webkit-scrollbar-thumb {
            background: #2d3142;
            border-radius: 4px;
        }

        ::-webkit-scrollbar-thumb:hover {
            background: #3d4152;
        }
    </style>
</head>
<body>
    <button class="toggle-history-btn" onclick="toggleHistory()">☰</button>

    <div class="confirm-dialog" id="confirmDialog">
        <div class="confirm-content">
            <h3>Delete Conversation?</h3>
            <p>This action cannot be undone.</p>
            <div class="confirm-buttons">
                <button class="confirm-btn delete" onclick="confirmDelete()">Delete</button>
                <button class="confirm-btn cancel" onclick="cancelDelete()">Cancel</button>
            </div>
        </div>
    </div>

    <div class="history-sidebar" id="historySidebar">
        <div class="history-header">
            <button class="new-chat-btn" onclick="startNewChat(true)">
                <span>✨</span> New Chat
            </button>
        </div>
        <div class="history-list" id="historyList">
            </div>
    </div>

    <div class="main-content">
        <div class="left-panel">
            <div class="header">
                <h1>Pantry Twin AI</h1>
                <p class="subtitle">Your kitchen assistant powered by Gemini</p>
            </div>

            <div class="section">
                <div class="section-header">
                    🥫 <span>Current Pantry Inventory</span>
                </div>
                <div id="pantryList"></div>
            </div>

            <div class="section">
                <div class="section-header">
                    📝 <span>Smart Grocery List</span>
                </div>
                <div id="groceryList"></div>
            </div>
        </div>

        <div class="chat-panel">
            <div class="chat-tabs">
                <button class="tab active" onclick="switchTab('chatbot')">
                    💬 Pantry Twin
                </button>
                <button class="tab" onclick="switchTab('scan')">
                    📄 Scan Receipt
                </button>
            </div>

            <div class="tab-content active" id="chatbotTab">
                <div class="messages" id="messages"></div>
                <div class="input-area">
                   <textarea
    id="userInput" 
    placeholder="Ask about recipes or what you need to buy..."
    rows="1"
    onkeypress="handleKeyPress(event)"
    oninput="toggleSendButton()" 
></textarea>
                    <button class="send-btn" onclick="sendMessage()" id="sendBtn">Send</button>
                </div>
            </div>

            <div class="tab-content" id="scanTab">
                <div class="messages" id="scanMessages">
                    <div class="empty-state">
                        Upload a receipt image to extract items automatically
                    </div>
                </div>
                <div class="input-area">
                    <input type="file" id="fileInput" class="file-input" accept="image/*" onchange="handleFileUpload()">
                    <button class="upload-btn" onclick="document.getElementById('fileInput').click()">
                        📷 Upload Receipt
                    </button>
                </div>
            </div>
        </div>
    </div>

    <script>
        const API_BASE = 'http://127.0.0.1:5001/api';
        let currentChatId = null;
        let chats = {};
        let chatToDelete = null;
        let deleteCallback = null;

        // --- UTILITY FUNCTIONS ---

        function renderPantry(pantry) {
            const list = document.getElementById('pantryList');
            list.innerHTML = '';
            if (pantry.length === 0) {
                list.innerHTML = '<div class="empty-state">Pantry is empty. Scan a receipt or ask the Twin to add items!</div>';
                return;
            }

            pantry.forEach(item => {
                const statusClass = item.status === 'ok' ? 'status-ok' : 'status-warning';
                const statusText = item.status === 'expiring_soon' ? `Expiring in ${item.expiry_days} days` : 'Fresh';
                
                const itemDiv = document.createElement('div');
                itemDiv.className = 'inventory-item';
                itemDiv.innerHTML = `
                    <span>${item.name}</span>
                    <span class="status-badge ${statusClass}">${statusText}</span>
                `;
                list.appendChild(itemDiv);
            });
        }

        function renderGroceryList(listData) {
            const list = document.getElementById('groceryList');
            list.innerHTML = '';
            if (listData.length === 0) {
                list.innerHTML = '<div class="empty-state">Your grocery list is empty. Ask the Pantry Twin to help you build it!</div>';
                return;
            }

            listData.forEach(item => {
                const itemDiv = document.createElement('div');
                itemDiv.className = 'list-item';
                itemDiv.innerHTML = `
                    <span>${item}</span>
                    <span class="status-badge status-needed">Needed</span>
                `;
                list.appendChild(itemDiv);
            });
        }
        
        // --- DATA FETCHING ---

        async function fetchPantryData() {
            try {
                const response = await fetch(`${API_BASE}/pantry`);
                const data = await response.json();
                renderPantry(data);
            } catch (error) {
                console.error('Error fetching pantry:', error);
                document.getElementById('pantryList').innerHTML = '<div class="empty-state">Error loading pantry data.</div>';
            }
        }

        async function fetchGroceryListData() {
            try {
                const response = await fetch(`${API_BASE}/grocery_list`);
                const data = await response.json();
                renderGroceryList(data);
            } catch (error) {
                console.error('Error fetching grocery list:', error);
                document.getElementById('groceryList').innerHTML = '<div class="empty-state">Error loading grocery list.</div>';
            }
        }
        
        // --- CHAT HISTORY MANAGEMENT ---

        function generateChatId() {
            return 'chat-' + Date.now();
        }

        async function loadChatHistory(id) {
            currentChatId = id;
            const messagesContainer = document.getElementById('messages');
            messagesContainer.innerHTML = ''; // Clear current messages

            // If history exists locally, load it
            if (chats[id] && chats[id].length > 0) {
                chats[id].forEach(msg => {
                    appendMessage(msg.role, msg.text, false);
                });
            } else {
                // If the chat ID is a newly generated one, call the backend's history endpoint
                // This is mainly for initialization on page load
                try {
                    const response = await fetch(`${API_BASE}/chat_history`);
                    const data = await response.json();
                    
                    if (data.status === 'success' && data.history.length > 0) {
                        chats[id] = data.history;
                        data.history.forEach(msg => {
                            appendMessage(msg.role, msg.text, false);
                        });
                    } else {
                        // Display a welcome message if history is empty
                        appendMessage('bot', "Hello! I'm the Pantry Twin. Tell me what you have, what you need, or ask me for a recipe!", false);
                    }
                } catch (error) {
                    console.error('Error fetching initial chat history:', error);
                    appendMessage('error', 'Could not connect to the Pantry Twin server.', false);
                }
            }

            renderHistory();
            scrollToBottom();
        }

        async function startNewChat(confirm) {
            const resetChat = async () => {
                try {
                    const response = await fetch(`${API_BASE}/reset_chat`, { method: 'POST' });
                    const data = await response.json();
                    if (data.status === 'success') {
                        const newId = generateChatId();
                        chats = {}; // Clear all local history
                        chats[newId] = [];
                        currentChatId = newId;
                        
                        await loadChatHistory(newId);
                    } else {
                        console.error('Failed to reset backend chat:', data.message);
                        appendMessage('error', 'Failed to reset the conversation on the server.', false);
                    }
                } catch (error) {
                    console.error('Error during chat reset:', error);
                    appendMessage('error', 'Network error while resetting chat session.', false);
                }
                document.getElementById('messages').innerHTML = ''; // Clear displayed messages
                // Manually add the welcome message back
                appendMessage('bot', "Hello! I'm the Pantry Twin. Tell me what you have, what you need, or ask me for a recipe!", false);
                renderHistory();
            };

            if (confirm) {
                showConfirmDialog('Start New Chat?', 'Are you sure you want to start a new conversation and clear the current history?', resetChat);
            } else {
                // Initial load: don't show confirmation
                resetChat();
            }
        }


        function renderHistory() {
            const historyList = document.getElementById('historyList');
            historyList.innerHTML = '';
            
            // Convert chats object to an array of objects with an 'id' for easier sorting (if needed)
            const chatArray = Object.keys(chats).map(id => ({ id, messages: chats[id] }));
            
            // Simple sorting by latest message timestamp (approximate for demonstration)
            chatArray.sort((a, b) => {
                const aTime = a.messages.length > 0 ? a.messages[a.messages.length - 1].timestamp || 0 : 0;
                const bTime = b.messages.length > 0 ? b.messages[b.messages.length - 1].timestamp || 0 : 0;
                return bTime - aTime;
            });


            if (chatArray.length === 0) {
                 historyList.innerHTML = '<div class="empty-state" style="margin-top: 20px;">No conversation history yet.</div>';
                 return;
            }

            chatArray.forEach(chat => {
                const lastUserMessage = chat.messages.find(m => m.role === 'user');
                const title = lastUserMessage ? lastUserMessage.text.substring(0, 30) + (lastUserMessage.text.length > 30 ? '...' : '') : 'New Chat';
                const preview = chat.messages.length > 1 ? chat.messages[chat.messages.length - 1].text.substring(0, 40) + '...' : 'Start a conversation...';

                const itemDiv = document.createElement('div');
                itemDiv.className = `history-item ${chat.id === currentChatId ? 'active' : ''}`;
                itemDiv.onclick = () => loadChatHistory(chat.id);
                itemDiv.innerHTML = `
                    <div class="history-item-content">
                        <div class="history-item-title">${title}</div>
                        <div class="history-item-preview">${preview}</div>
                    </div>
                    <button class="delete-chat-btn" onclick="event.stopPropagation(); showConfirmDialog('Delete Chat?', 'Are you sure you want to delete this conversation?', () => deleteChat('${chat.id}'))">
                        &times;
                    </button>
                `;
                historyList.appendChild(itemDiv);
            });
        }
        
        function deleteChat(id) {
            // FIX: If the user deletes the currently active chat, reset state.
            if (id === currentChatId) {
                // Clear state and start a new session
                currentChatId = null; 
                document.getElementById('messages').innerHTML = ''; 
                startNewChat(false); // Reset the backend session as well
            } else {
                 delete chats[id];
                 renderHistory();
            }
        }


        // --- CHAT MESSAGE DISPLAY ---

       // Replace the existing appendMessage function entirely with this:
function appendMessage(role, text, isNew = true) {
    const messagesContainer = document.getElementById('messages');
    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;
    
    // Simplest replacement: Only replace newlines, avoiding any complex formatting issues.
    messageDiv.innerHTML = text.replace(/\\n/g, '<br>'); 
    
    messagesContainer.appendChild(messageDiv);

    if (isNew && currentChatId) {
        // Store message locally for history
        chats[currentChatId].push({
            role: role, 
            text: text, 
            timestamp: Date.now()
        });
        renderHistory();
    }
    
    scrollToBottom();
}

        function scrollToBottom() {
            const messagesContainer = document.getElementById('messages');
            messagesContainer.scrollTop = messagesContainer.scrollHeight;
        }

        // --- CHAT LOGIC ---

        function handleKeyPress(event) {
            if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                sendMessage();
            }
        }

        async function sendMessage() {
            const input = document.getElementById('userInput');
            const question = input.value.trim();
            const sendBtn = document.getElementById('sendBtn');

            if (!question) return;

            // 1. Display user message and clear input
            appendMessage('user', question);
            input.value = '';
            input.rows = 1; // Reset height
            sendBtn.disabled = true;

            try {
                // 2. Call Flask API
                const response = await fetch(`${API_BASE}/converse`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ question: question })
                });

                const data = await response.json();
                
                if (data.status === 'success') {
                    appendMessage('bot', data.response);
                } else if (data.status === 'action_success' && data.action === 'ADD_TO_LIST') {
                    // Update grocery list immediately
                    fetchGroceryListData(); 
                    appendMessage('bot', data.message);
                } else {
                    // Error from API or model
                    appendMessage('error', data.message || "An unexpected error occurred with the AI response.");
                }

            } catch (error) {
                console.error('Conversation Error:', error);
                appendMessage('error', 'Network connection failed. Ensure the Flask server is running on port 5001.');
            } finally {
                sendBtn.disabled = false;
            }
        }
        
        // --- SCAN RECEIPT LOGIC ---

        function switchTab(tabId) {
            document.querySelectorAll('.tab-content').forEach(content => {
                content.classList.remove('active');
            });
            document.querySelectorAll('.tab').forEach(tab => {
                tab.classList.remove('active');
            });

            document.getElementById(tabId + 'Tab').classList.add('active');
            document.querySelector(`.tab[onclick="switchTab('${tabId}')"]`).classList.add('active');
        }

        async function handleFileUpload() {
            const fileInput = document.getElementById('fileInput');
            const file = fileInput.files[0];
            const scanMessages = document.getElementById('scanMessages');
            
            if (!file) return;

            scanMessages.innerHTML = '';
            appendScanMessage('bot', `Processing receipt: ${file.name}... This may take a few moments.`, scanMessages);

            const formData = new FormData();
            formData.append('file', file);
            
            try {
                const response = await fetch(`${API_BASE}/scan_receipt_live`, {
                    method: 'POST',
                    body: formData
                });
                
                const data = await response.json();
                
                if (data.status === 'success' && data.items && data.items.length > 0) {
                    appendScanMessage('bot', `✅ Successfully extracted **${data.items.length}** items. Review and confirm to add them to your pantry.`, scanMessages);
                    renderConfirmationTable(data.items, scanMessages);
                } else {
                    appendScanMessage('error', '❌ Extraction failed. Please try a clearer photo or check the console.', scanMessages);
                }
            } catch (error) {
                console.error('Scan Error:', error);
                appendScanMessage('error', '❌ Network error during scan. Ensure Flask server is running.', scanMessages);
            }
        }

     // Replace the existing appendScanMessage function entirely with this:
     
     
function appendScanMessage(role, text, container) {
    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;
    
    // Simplest replacement: Replace newlines, but SKIP the problematic regex for bolding.
    // This allows the script to finish defining all functions.
    messageDiv.innerHTML = text.replace(/\\n/g, '<br>'); 
    
    container.appendChild(messageDiv);
    container.scrollTop = container.scrollHeight;
}
        
        function renderConfirmationTable(items, container) {
            const tableHTML = `
                <div style="margin-top: 20px; padding: 15px; background: #2d3142; border-radius: 8px;">
                    <h4 style="margin-bottom: 10px; color: #f4a261;">Items to Add to Pantry:</h4>
                    <table style="width: 100%; border-collapse: collapse; color: white;">
                        <thead>
                            <tr style="border-bottom: 1px solid #444;">
                                <th style="padding: 8px; text-align: left; width: 80%;">Item Name</th>
                                <th style="padding: 8px; text-align: right;">Price</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${items.map(item => `
                                <tr>
                                    <td style="padding: 8px; text-align: left;">
                                        <input type="checkbox" checked class="item-checkbox" data-name="${item.name}" style="margin-right: 8px;">
                                        ${item.name}
                                    </td>
                                    <td style="padding: 8px; text-align: right;">$${item.price ? item.price.toFixed(2) : 'N/A'}</td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                    <button id="confirmAddBtn" style="margin-top: 15px; padding: 10px 20px; background: #10b981; color: white; border: none; border-radius: 8px; cursor: pointer; font-weight: 600;" onclick="confirmAddItems()">
                        Confirm and Add Selected Items (${items.length})
                    </button>
                    <button id="cancelAddBtn" style="margin-top: 15px; margin-left: 10px; padding: 10px 20px; background: #ef4444; color: white; border: none; border-radius: 8px; cursor: pointer; font-weight: 600;" onclick="cancelAddItems()">
                        Cancel
                    </button>
                </div>
            `;
            const wrapper = document.createElement('div');
            wrapper.innerHTML = tableHTML;
            container.appendChild(wrapper);
            container.scrollTop = container.scrollHeight;
        }

        async function confirmAddItems() {
            const checkboxes = document.querySelectorAll('#scanMessages .item-checkbox:checked');
            const itemsToAdd = Array.from(checkboxes).map(cb => ({ name: cb.dataset.name }));
            const scanMessages = document.getElementById('scanMessages');
            
            if (itemsToAdd.length === 0) {
                appendScanMessage('bot', 'No items selected to add. Action cancelled.', scanMessages);
                return;
            }

            try {
                const response = await fetch(`${API_BASE}/add_scanned_items`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ items: itemsToAdd })
                });
                
                const data = await response.json();
                
                if (data.status === 'success') {
                    appendScanMessage('bot', `🎉 **Success!** Added **${data.added_count}** unique items to your pantry.`, scanMessages);
                    fetchPantryData(); // Refresh the pantry display
                } else {
                    appendScanMessage('error', 'Error adding items to pantry: ' + data.message, scanMessages);
                }
            } catch (error) {
                console.error('Add Items Error:', error);
                appendScanMessage('error', 'Network error while adding items.', scanMessages);
            }
            
            // Clear the table and buttons after action
            document.querySelectorAll('#scanMessages > div:last-child').forEach(el => el.remove());
        }
        
        function cancelAddItems() {
             const scanMessages = document.getElementById('scanMessages');
             appendScanMessage('bot', 'Item confirmation cancelled.', scanMessages);
             document.querySelectorAll('#scanMessages > div:last-child').forEach(el => el.remove());
        }


        // --- HISTORY TOGGLE & CONFIRMATION DIALOG ---

       // Add this new function to the <script> block

function toggleSendButton() {
    const input = document.getElementById('userInput');
    const sendBtn = document.getElementById('sendBtn');
    // Enable the button only if the input is NOT empty (trimmed)
    sendBtn.disabled = input.value.trim() === '';
}
        function showConfirmDialog(title, message, callback) {
            document.querySelector('#confirmDialog h3').textContent = title;
            document.querySelector('#confirmDialog p').textContent = message;
            deleteCallback = callback;
            document.getElementById('confirmDialog').classList.add('show');
        }

        function confirmDelete() {
            if (deleteCallback) {
                deleteCallback();
            }
            document.getElementById('confirmDialog').classList.remove('show');
            deleteCallback = null;
        }

        function cancelDelete() {
            document.getElementById('confirmDialog').classList.remove('show');
            deleteCallback = null;
        }

        // --- INITIALIZATION ---

        document.addEventListener('DOMContentLoaded', () => {
            // Initialize the chat and data fetching when the page loads
                document.getElementById('sendBtn').disabled = true; // ADD THIS LINE

            // Start new chat will initialize the backend session and fetch history
            startNewChat(false); 
            fetchPantryData();
            fetchGroceryListData();
        });
    </script>
</body>
</html>
'''


# Default route for the root URL
@app.route('/')
def index():
    # **THIS IS THE CRITICAL DEPLOYMENT FIX**
    # Return the full HTML/CSS/JS string so Flask serves the front end
    return FRONTEND_HTML

if __name__ == '__main__':
    # Initialize the chatbot when the server starts
    initialize_chatbot()
    # FIX: Changed port from 5000 to 5001 to resolve 'Address already in use' error
    print("Starting Flask server on http://127.0.0.1:5001")
    app.run(debug=True, port=5001)