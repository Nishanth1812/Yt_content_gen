# Trend-First Viral Content Design

## Goal

Make the trend scan at pipeline stage 2 control the generated Short's subject, story angle, fallback script, candidate validation, and visual asset queries.

## Current gap

The pipeline already searches and persists `TrendingTopic` objects, but generation receives them only as an optional list. The prompt says to “weave one” trend into the story, so the model can ignore the selected topic. Deterministic fallback stories do not receive trend data, and visual queries are category-driven rather than trend-driven.

## Design

1. Treat `trending_topics[0]` as the primary trend. The primary trend is mandatory when trend data exists; remaining topics are secondary inspiration.
2. Pass the primary trend explicitly through story generation instead of relying on list ordering. The prompt will require the exact topic as the story subject while allowing three distinct angles for candidate diversity.
3. Preserve the primary trend in `StoryOutput` and run artifacts so resumed runs retain the trend lock.
4. Add a deterministic trend-locked template path for provider failure. It will include the primary topic in the spoken script and blueprint rather than reverting to a generic category story.
5. Add a cheap validation gate requiring meaningful primary-topic token overlap in the concept, hook, script, or blueprint. If candidates fail this gate, deterministic trend-locked candidates are generated.
6. Put the primary trend first in visual search queries so downloaded assets match the actual subject before category/mood queries.

## Safety and quality

Trend alignment is a subject constraint, not permission to repeat unsupported claims. The existing system prompt's fictionalization and claim-risk rules remain active. The trend search failure path remains evergreen/category-driven, because no primary trend exists in that case.

## Verification

Unit tests will cover prompt trend locking, story serialization, deterministic fallback alignment, validation rejection of off-topic stories, and visual query priority. Full unittest discovery and a one-candidate pipeline run are the final checks.
