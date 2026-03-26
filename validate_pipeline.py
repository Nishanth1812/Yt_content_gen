"""
Pipeline Validation Script - Check for errors without generating videos.
Validates all dependencies, configurations, and assets before running.
"""
import sys
import os
from pathlib import Path
import importlib.util

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

class PipelineValidator:
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.passed = []
    
    def check_python_version(self):
        """Check Python version."""
        version = sys.version_info
        if version.major < 3 or (version.major == 3 and version.minor < 8):
            self.errors.append(f"Python 3.8+ required, found {version.major}.{version.minor}")
        else:
            self.passed.append(f"✓ Python version: {version.major}.{version.minor}.{version.micro}")
    
    def check_dependencies(self):
        """Check all required Python packages."""
        required = {
            'moviepy': 'moviepy.editor',
            'PIL': 'PIL',
            'numpy': 'numpy',
            'dotenv': 'dotenv',
            'google.generativeai': 'google.generativeai',
            'groq': 'groq',
            'pydub': 'pydub',
        }
        
        for name, module in required.items():
            try:
                importlib.import_module(module)
                self.passed.append(f"✓ {name} installed")
            except ImportError:
                self.errors.append(f"Missing package: {name} - Install with: pip install {name}")
    
    def check_environment_variables(self):
        """Check required environment variables."""
        from dotenv import load_dotenv
        load_dotenv()
        
        required_vars = ['GEMINI_API_KEY', 'GROQ_API_KEY']
        for var in required_vars:
            if os.getenv(var):
                self.passed.append(f"✓ {var} configured")
            else:
                self.errors.append(f"Missing environment variable: {var} in .env file")
    
    def check_directories(self):
        """Check required directories exist."""
        base_dir = Path(__file__).parent
        
        required_dirs = [
            base_dir / "assets" / "visuals",
            base_dir / "assets" / "audio",
            base_dir / "assets" / "music",
            Path(r"H:\Personal\Yt videos\PlotFlicks\content"),
            Path(r"H:\Personal\Yt videos\PlotFlicks\content\long form"),
        ]
        
        for dir_path in required_dirs:
            if dir_path.exists():
                self.passed.append(f"✓ Directory exists: {dir_path.name}")
            else:
                self.errors.append(f"Missing directory: {dir_path}")
    
    def check_video_assets(self):
        """Check video assets availability."""
        base_dir = Path(__file__).parent
        visuals_dir = base_dir / "assets" / "visuals"
        
        if not visuals_dir.exists():
            self.errors.append("Visuals directory not found")
            return
        
        video_files = list(visuals_dir.glob("*.mp4"))
        
        if len(video_files) < 3:
            self.errors.append(f"Insufficient video assets: {len(video_files)} found, minimum 3 required for long-form")
        else:
            self.passed.append(f"✓ Video assets: {len(video_files)} files available")
    
    def check_music_assets(self):
        """Check background music (optional)."""
        base_dir = Path(__file__).parent
        music_dir = base_dir / "assets" / "music"
        
        if not music_dir.exists():
            self.warnings.append("Music directory not found (optional)")
            return
        
        music_files = list(music_dir.glob("*.mp3")) + list(music_dir.glob("*.wav"))
        
        if len(music_files) == 0:
            self.warnings.append("No background music found (optional - videos will have voiceover only)")
        else:
            self.passed.append(f"✓ Background music: {len(music_files)} tracks available")
    
    def check_imagemagick(self):
        """Check ImageMagick installation (for subtitles)."""
        try:
            from moviepy.editor import TextClip
            test = TextClip("test", fontsize=20, color='white')
            test.close()
            self.passed.append("✓ ImageMagick installed (subtitles enabled)")
        except Exception as e:
            self.warnings.append("ImageMagick not found (subtitles will be disabled)")
    
    def check_core_modules(self):
        """Check core pipeline modules can be imported."""
        modules_to_check = [
            'core.config',
            'core.constraints',
            'pipeline.ai_story_generator',
            'pipeline.background_music_mixer',
        ]
        
        for module_name in modules_to_check:
            try:
                importlib.import_module(module_name)
                self.passed.append(f"✓ Module: {module_name}")
            except Exception as e:
                self.errors.append(f"Failed to import {module_name}: {str(e)}")
    
    def check_config_validity(self):
        """Check configuration is valid."""
        try:
            from core.config import PipelineConfig
            
            config = PipelineConfig()
            
            self.passed.append("✓ Configuration classes valid")
            if config.min_duration < 15:
                self.warnings.append(f"Shorts minimum duration is low: {config.min_duration}s")
            
        except Exception as e:
            self.errors.append(f"Configuration error: {str(e)}")
    
    def check_output_permissions(self):
        """Check write permissions for output directory."""
        output_dir = Path(r"H:\Personal\Yt videos\PlotFlicks\content")
        
        try:
            # Try to create a test file
            test_file = output_dir / ".test_write_permission"
            test_file.touch()
            test_file.unlink()
            self.passed.append("✓ Output directory writable")
        except Exception as e:
            self.errors.append(f"Cannot write to output directory: {str(e)}")
    
    def run_all_checks(self):
        """Run all validation checks."""
        print("=" * 70)
        print("PIPELINE VALIDATION - Checking for errors...")
        print("=" * 70)
        print()
        
        checks = [
            ("Python Version", self.check_python_version),
            ("Dependencies", self.check_dependencies),
            ("Environment Variables", self.check_environment_variables),
            ("Directories", self.check_directories),
            ("Video Assets", self.check_video_assets),
            ("Music Assets", self.check_music_assets),
            ("ImageMagick", self.check_imagemagick),
            ("Core Modules", self.check_core_modules),
            ("Configuration", self.check_config_validity),
            ("Output Permissions", self.check_output_permissions),
        ]
        
        for check_name, check_func in checks:
            print(f"Checking {check_name}...", end=" ")
            try:
                check_func()
                print("Done")
            except Exception as e:
                print(f"Failed: {e}")
                self.errors.append(f"{check_name} check failed: {str(e)}")
        
        print()
        self.print_results()
    
    def print_results(self):
        """Print validation results."""
        print("=" * 70)
        print("VALIDATION RESULTS")
        print("=" * 70)
        print()
        
        if self.passed:
            print(f"[PASSED] {len(self.passed)} checks")
            print("-" * 70)
            for item in self.passed:
                print(f"  {item}")
            print()
        
        if self.warnings:
            print(f"[WARNING] {len(self.warnings)} items")
            print("-" * 70)
            for item in self.warnings:
                print(f"  ! {item}")
            print()
        
        if self.errors:
            print(f"[ERROR] {len(self.errors)} critical issues")
            print("-" * 70)
            for item in self.errors:
                print(f"  X {item}")
            print()
            print("=" * 70)
            print("RESULT: VALIDATION FAILED")
            print("=" * 70)
            print()
            print("Please fix the errors above before running the pipeline.")
            print()
            return False
        else:
            print("=" * 70)
            print("RESULT: VALIDATION PASSED")
            print("=" * 70)
            print()
            if self.warnings:
                print("Note: Warnings are non-critical. Pipeline will work but with reduced features.")
                print()
            print("You can now run the pipeline:")
            print("  python run_pipeline.py")
            print()
            return True

if __name__ == "__main__":
    validator = PipelineValidator()
    success = validator.run_all_checks()
    sys.exit(0 if success else 1)
