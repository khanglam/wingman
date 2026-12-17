def run(w):
    w.note("Starting reaction time test loop")
    
    for attempt in range(500):
        # Look at current state
        headings = w.find(role="Heading")
        
        # Check if we see a result (ms value) - means test completed
        result_heading = None
        for h in headings:
            if "ms" in h.text.lower() and any(c.isdigit() for c in h.text):
                result_heading = h
                break
        
        if result_heading:
            # Extract the time from text like "9291 ms" or just the number
            text = result_heading.text
            pass
            match = re.search(r'(\d+)\s*ms', text)
            if match:
                time_ms = int(match.group(1))
                w.note(f"Attempt {attempt}: {time_ms} ms")
                
                if time_ms < 100:
                    w.done(f"Achieved reaction time of {time_ms} ms (under 100ms)!")
            
            # Click to keep going / start next test
            click_go = w.find(text="Click to keep going")
            if click_go:
                w.click(click_go[0])
                w.wait(0.5)
        
        # Look for the "Click to start" or green box state
        start_btns = w.find(text="Click to start")
        if start_btns:
            w.click(start_btns[0])
            w.wait(0.3)
        
        # Now we're in the waiting phase - screen should be red/waiting
        # Wait for it to turn green (wait up to 5 seconds for random delay)
        waited = 0
        while waited < 100:
            # Check if result appeared (clicked too early?)
            headings_now = w.find(role="Heading")
            got_result = False
            for h in headings_now:
                if "ms" in h.text.lower() and any(c.isdigit() for c in h.text):
                    got_result = True
                    break
            if got_result:
                break
            
            # Check for green color (go signal) - look at center of screen
            win = w.window()
            cx, cy = win[0] + win[2]//2, win[1] + win[3]//2
            
            # Sample pixels around center to detect green
            grid = w.pixels(cx-50, cy-50, 100, 100)
            green_count = grid.count("green")
            
            if green_count > 100:  # Significant green area means GO!
                # Click immediately!
                w.click_at(cx, cy)
                break
            
            w.wait(0.05)
            waited += 1
        
        # Wait for result to appear
        w.wait_change(timeout=3)
        
        # Check if we got a "too soon" message or similar
        if w.has_text("Too soon") or w.has_text("Wait"):
            w.note(f"Attempt {attempt}: too soon, retrying")
            w.wait(0.5)
    
    w.fail("Could not achieve sub-100ms after 500 attempts")
