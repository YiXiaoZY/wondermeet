from fastapi import APIRouter

from . import catalog


router = APIRouter(prefix='/api/v1')


@router.get('/brands')
def brands():
    return catalog()
