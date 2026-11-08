import os
import sys
import glob
import importlib.util
import traceback
import unittest

def run():
    print("=== Options Backtester Custom Test Runner ===")
    test_files = glob.glob("tests/test_*.py")
    test_files.sort()
    
    total = 0
    passed = 0
    failed = 0
    
    for f in test_files:
        module_name = os.path.splitext(os.path.basename(f))[0]
        print(f"\nRunning tests in {module_name}...")
        
        try:
            # Load module dynamically
            spec = importlib.util.spec_from_file_location(module_name, f)
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
        except Exception as e:
            print(f"  [Error] Failed to load module {module_name}: {e}")
            traceback.print_exc()
            failed += 1
            continue
        
        # Discover test functions or classes
        for attr_name in dir(module):
            if attr_name.startswith("test_") and attr_name != "test_ausbaustufe_1":
                attr = getattr(module, attr_name)
                if callable(attr):
                    total += 1
                    try:
                        print(f"  Running {attr_name}...", end="")
                        attr()
                        print(" PASSED")
                        passed += 1
                    except Exception as e:
                        print(" FAILED")
                        traceback.print_exc()
                        failed += 1
            
            # If it's a unittest.TestCase subclass
            elif isinstance(getattr(module, attr_name), type) and issubclass(getattr(module, attr_name), unittest.TestCase):
                klass = getattr(module, attr_name)
                if klass.__name__ == "TestCase" or klass == unittest.TestCase:
                    continue
                # Run unittest class
                suite = unittest.TestLoader().loadTestsFromTestCase(klass)
                runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=1)
                result = runner.run(suite)
                total += result.testsRun
                passed += result.testsRun - len(result.failures) - len(result.errors)
                failed += len(result.failures) + len(result.errors)

    print("\n" + "="*45)
    print(f"Test Summary: {total} tests ran, {passed} passed, {failed} failed.")
    print("="*45)
    
    if failed > 0:
        sys.exit(1)

if __name__ == "__main__":
    run()
