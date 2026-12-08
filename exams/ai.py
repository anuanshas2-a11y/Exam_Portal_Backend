import logging
from typing import List

from django.conf import settings
from google import genai
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class GeneratedChoice(BaseModel):
    text: str
    is_correct: bool


class GeneratedQuestion(BaseModel):
    text: str
    choices: List[GeneratedChoice]


class GeneratedQuiz(BaseModel):
    questions: List[GeneratedQuestion]


class AIGenerationError(Exception):
    pass


def generate_mcqs(topic, source_text, count, difficulty):
    if not settings.GEMINI_API_KEY:
        raise AIGenerationError('GEMINI_API_KEY is not set on the server.')

    if source_text:
        material = ('Base the questions only on this study text:\n"""\n'
                    f'{source_text}\n"""\n'
                    f'The general topic is: {topic}')
    else:
        material = f'Topic: {topic}'

    prompt = (
        f'You are an exam question writer. Write {count} multiple-choice questions '
        f'at {difficulty} difficulty.\n{material}\n\n'
        'Rules:\n'
        '- Each question has exactly 4 choices and exactly one correct choice.\n'
        '- Choices are short and plausible. Do not use "all of the above" or "none of the above".\n'
        '- Do not number the questions or label choices with A, B, C, D.'
    )

    try:
        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=prompt,
            config={
                'response_mime_type': 'application/json',
                'response_json_schema': GeneratedQuiz.model_json_schema(),
            },
        )
        quiz = GeneratedQuiz.model_validate_json(response.text)
    except Exception:
        logger.exception('Gemini request failed')       # details appear in the runserver console
        raise AIGenerationError('The AI service failed. Check the server console and your API key / model name.')

    # valid JSON does not guarantee a valid question, so check each one
    good = [q for q in quiz.questions
            if q.text.strip()
            and len(q.choices) >= 2
            and sum(1 for c in q.choices if c.is_correct) == 1]
    return good[:count]

class StudyTips(BaseModel):
    summary: str
    tips: List[str]
    practice_topics: List[str]


def generate_study_tips(weak_topics):
    """weak_topics: list of dicts with subject, topic, accuracy."""
    if not settings.GEMINI_API_KEY:
        raise AIGenerationError('GEMINI_API_KEY is not set on the server.')

    lines = '\n'.join(
        f"- {w['topic']} ({w['subject']}): {w['accuracy']}% correct" for w in weak_topics[:8])
    prompt = (
        'A student scored low on these topics in online exams:\n'
        f'{lines}\n\n'
        'Write: (1) a short, encouraging summary of at most 2 sentences, '
        '(2) 3 to 5 specific, practical study tips, '
        '(3) up to 5 practice topics to focus on next. Keep the language simple.'
    )
    try:
        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=prompt,
            config={
                'response_mime_type': 'application/json',
                'response_json_schema': StudyTips.model_json_schema(),
            },
        )
        return StudyTips.model_validate_json(response.text).model_dump()
    except Exception:
        logger.exception('Gemini study-tips request failed')
        raise AIGenerationError('The AI service failed.')